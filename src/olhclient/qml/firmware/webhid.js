// Injected at document creation. The vendor's code continues to own all firmware commands.
(() => {
    'use strict';
    if (window.top !== window || location.origin !== 'https://www.corsair.com' ||
        location.pathname !== '/firmware-updater/index.html') return;

    // Match the application's language when Corsair chooses its initial locale.
    Object.defineProperty(navigator, 'language', {value: 'en-US'});
    Object.defineProperty(navigator, 'languages', {value: ['en-US', 'en']});

    // Corsair registers a beforeunload handler that prevents navigation during
    // critical operations. Track that protection as well as the visible progress,
    // so a locale change or revised progress screen cannot make it safe to close.
    const criticalHandlers = new Set();
    const addListener = window.addEventListener;
    const removeListener = window.removeEventListener;
    window.addEventListener = function (type, listener, ...args) {
        if (type === 'beforeunload' && typeof listener === 'function' &&
            /preventDefault|returnValue/.test(Function.prototype.toString.call(listener))) {
            criticalHandlers.add(listener);
        }
        return addListener.call(this, type, listener, ...args);
    };
    window.removeEventListener = function (type, listener, ...args) {
        if (type === 'beforeunload') criticalHandlers.delete(listener);
        return removeListener.call(this, type, listener, ...args);
    };

    const ready = new Promise((resolve, reject) => {
        let attempts = 0;
        function connect() {
            if (typeof QWebChannel === 'function' && window.qt?.webChannelTransport) {
                new QWebChannel(qt.webChannelTransport, channel => resolve(channel.objects.firmware));
            } else if (++attempts < 200) {
                setTimeout(connect, 25);
            } else {
                reject(new Error('The in-app HID connection could not be initialized.'));
            }
        }
        connect();
    });

    async function call(method, ...args) {
        const bridge = await ready;
        return new Promise(resolve => bridge[method](...args, resolve));
    }

    async function checked(method, ...args) {
        const error = await call(method, ...args);
        if (error) throw new DOMException(error, 'NotAllowedError');
    }

    function eventWith(eventName, values) {
        const event = new Event(eventName);
        for (const [key, value] of Object.entries(values)) {
            Object.defineProperty(event, key, {value, enumerable: true});
        }
        return event;
    }

    const pendingWrites = new Map();
    let nextRequest = 0;

    class HIDDevice extends EventTarget {
        constructor(info) {
            super();
            this.vendorId = info.vendorId;
            this.productId = info.productId;
            this.productName = info.productName;
            this.collections = info.collections;
            this.opened = false;
            Object.defineProperty(this, '_id', {value: info.id});
        }
        async open() {
            if (!this.opened) await checked('openDevice', this._id);
            this.opened = true;
        }
        async close() {
            await call('closeDevice', this._id);
            this.opened = false;
        }
        async sendReport(reportId, data) {
            if (!this.opened) throw new DOMException('Device is closed', 'InvalidStateError');
            const bytes = ArrayBuffer.isView(data)
                ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength) : new Uint8Array(data);
            const bridge = await ready;
            const request = String(++nextRequest);
            await new Promise((resolve, reject) => {
                pendingWrites.set(request, {resolve, reject});
                bridge.sendReport(request, this._id, reportId, Array.from(bytes), error => {
                    if (error && pendingWrites.delete(request)) reject(new DOMException(error, 'NetworkError'));
                });
            });
        }
    }

    function matches(device, filter) {
        return (filter.vendorId === undefined || device.vendorId === filter.vendorId) &&
            (filter.productId === undefined || device.productId === filter.productId) &&
            (filter.usagePage === undefined || device.collections.some(c => c.usagePage === filter.usagePage &&
                (filter.usage === undefined || c.usage === filter.usage)));
    }

    class HID extends EventTarget {
        constructor() {
            super();
            this.initialized = false;
            this.connected = new Map();
            this.refreshing = Promise.resolve();
        }
        refresh() {
            // Serialize enumeration so disconnect/reconnect events retain their ordering.
            this.refreshing = this.refreshing.catch(() => {}).then(async () => {
                const devices = await call('devices');
                const ids = new Set(devices.map(d => d.id));
                for (const [id, device] of this.connected) {
                    if (!ids.has(id)) {
                        this.connected.delete(id);
                        device.opened = false;
                        this.dispatchEvent(eventWith('disconnect', {device}));
                    }
                }
                for (const info of devices) {
                    if (!this.connected.has(info.id)) {
                        const device = new HIDDevice(info);
                        this.connected.set(info.id, device);
                        if (this.initialized) this.dispatchEvent(eventWith('connect', {device}));
                    }
                }
                this.initialized = true;
                return Array.from(this.connected.values());
            });
            return this.refreshing;
        }
        async getDevices() { return this.refresh(); }
        async requestDevice(options = {}) {
            // Access was explicitly authorized in the native confirmation dialog. The
            // bridge limits the actual device list to the chosen physical USB port.
            if (!navigator.userActivation.isActive) return [];
            const filters = options.filters || [];
            const exclude = options.exclusionFilters || [];
            return (await this.refresh()).filter(d =>
                (!filters.length || filters.some(f => matches(d, f))) && !exclude.some(f => matches(d, f)));
        }
    }

    const hid = new HID();
    Object.defineProperty(navigator, 'hid', {value: hid});
    ready.then(bridge => {
        bridge.reportWritten.connect((request, error) => {
            const pending = pendingWrites.get(request);
            if (!pending) return;
            pendingWrites.delete(request);
            if (error) pending.reject(new DOMException(error, 'NetworkError'));
            else pending.resolve();
        });
        bridge.devicesChanged.connect(() => hid.refresh());
        bridge.inputReport.connect((id, reportId, bytes) => {
            const device = hid.connected.get(id);
            if (device?.opened) {
                const data = new DataView(Uint8Array.from(bytes).buffer);
                device.dispatchEvent(eventWith('inputreport', {device, reportId, data}));
            }
        });

        // Observe the actual visible updater steps. The transfer percentage is per chip;
        // flashing has no reliable percentage and stays indeterminate until completion.
        let previous = '';
        let started = false;
        let lastCritical = 0;
        let previousVersion = '';
        function reportHeadsetVersion() {
            // The selected USB device is scoped by the native bridge. Read the
            // main headset's Current column, never a package or receiver version.
            const versions = new Set();
            for (const label of document.querySelectorAll('.body2.text-left')) {
                if (label.textContent.trim() !== 'Headset') continue;
                const row = label.parentElement;
                const header = row.parentElement.firstElementChild;
                if (header.children[0]?.textContent.trim() !== 'Module' ||
                    header.children[1]?.textContent.trim() !== 'Current') continue;
                const version = row.children[1]?.textContent.trim().match(/^v?(\d+\.\d+\.\d+)$/)?.[1];
                if (version) versions.add(version);
            }
            if (versions.size !== 1) return;
            const version = [...versions][0];
            if (version !== previousVersion) {
                previousVersion = version;
                bridge.reportVersion(version);
            }
        }
        function monitor() {
            const text = document.body?.innerText || '';
            let phase = 'ready', progress = -1, detail = '';
            if (/Update failed\.|Firmware update was not successful/i.test(text)) {
                phase = 'error'; detail = 'Corsair reported an update failure.';
            } else if (/Update successful\.|The update process has finished\./i.test(text)) {
                phase = 'complete'; progress = 100;
                detail = 'Follow any reconnection instructions, then finish to verify the installed version.';
            } else if (/Flashing Firmware to the device|Please wait while flashing completes/i.test(text)) {
                phase = 'flashing'; detail = 'Applying firmware and waiting for the device to restart.';
            } else if (/Uploading Firmware to the device/i.test(text)) {
                phase = 'uploading';
                const value = text.match(/Uploading Firmware to the device\s*(\d{1,3})\s*%/i);
                progress = value ? Number(value[1]) : -1;
                detail = 'Transferring firmware to the device.';
            } else if (/Reconnecting device|Device Pairing/i.test(text)) {
                phase = 'reconnecting'; detail = 'Waiting for the device to reconnect.';
            } else if (/BEFORE FIRMWARE UPDATE/i.test(text)) {
                phase = 'instructions'; detail = 'Follow the preparation instructions and start the update.';
            } else if (/The latest firmware version is installed/i.test(text) && !started) {
                phase = 'current'; detail = 'Corsair reports this device is up to date.';
            } else if (/Unable to retrieve the current version|This device is being used by another application/i.test(text)) {
                phase = 'blocked'; detail = 'Unable to access the device. Check USB permissions and close other hardware utilities.';
            }
            if (criticalHandlers.size && !['uploading', 'flashing', 'reconnecting'].includes(phase)) {
                const bar = document.querySelector('.transition-width[style]');
                const percent = bar?.style.width.match(/^(\d+(?:\.\d+)?)%$/);
                phase = percent ? 'uploading' : 'reconnecting';
                progress = percent ? Math.floor(Number(percent[1])) : -1;
                detail = percent ? 'Transferring firmware to the device.' : 'Corsair is performing a device update.';
            }
            if (['uploading', 'flashing', 'reconnecting'].includes(phase)) {
                started = true;
                lastCritical = Date.now();
                previousVersion = '';
            } else if (phase === 'complete' || phase === 'error') {
                started = false;
            } else if (started && phase !== 'instructions') {
                // Wait for short gaps between chip updates and USB restarts. If a
                // changed vendor screen has no success label, ask OpenLinkHub to verify.
                if (Date.now() - lastCritical < 2000) return;
                phase = 'review'; detail = 'Follow any remaining Corsair prompts, then finish to check the installed firmware.';
            }
            const key = JSON.stringify([phase, progress, detail]);
            if (key !== previous && text.trim()) {
                previous = key;
                bridge.reportStatus(phase, progress, detail);
            }
            if (phase === 'ready' || phase === 'current') reportHeadsetVersion();
        }
        // Mutations deliver stage changes before the next user interaction. The
        // interval also covers text rendered after layout or reconnection.
        new MutationObserver(monitor).observe(document, {subtree: true, childList: true, characterData: true});
        setInterval(monitor, 250);
    }).catch(error => console.error(error));
})();
