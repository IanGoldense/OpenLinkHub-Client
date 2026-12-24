"""The WebHID subset used by Corsair's firmware utility, backed by Linux hidraw.

Only vendor-defined HID collections on a user-selected physical USB port are exposed.
The vendor utility owns the update protocol and firmware validation.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal, Slot

from olhclient.core.firmware import CORSAIR_VID
from olhclient.keychron.hidraw import SYSFS_HIDRAW, DEV_DIR, _uevent

# Corsair's updater chooses the Bragi and SI Xpand vendor collections.
UPDATE_USAGES = {(0xFF42, 1), (0xFF90, 1)}


def report_collections(descriptor: bytes) -> list[dict]:
    """Read top-level collections and their report IDs and sizes from a HID descriptor.

    Reject interfaces with standard (e.g. keyboard or mouse) top-level collections.
    Report lengths include padding fields, and global Push/Pop and nested collections
    are handled so report boundaries match the HID descriptor.
    """
    collections = []
    globals_ = {4: 0, 0x74: 0, 0x84: 0, 0x94: 0}
    stack = []
    usage = 0
    depth = 0
    offset = 0
    reports = {0x80: "inputReports", 0x90: "outputReports", 0xB0: "featureReports"}
    try:
        while offset < len(descriptor):
            prefix = descriptor[offset]
            if prefix == 0xFE:
                return []
            size = (0, 1, 2, 4)[prefix & 3]
            if offset + 1 + size > len(descriptor):
                return []
            value = int.from_bytes(descriptor[offset + 1:offset + 1 + size], "little")
            offset += size + 1
            tag = prefix & 0xFC
            if tag in globals_:
                globals_[tag] = value
            elif tag == 0xA4:
                stack.append(globals_.copy())
            elif tag == 0xB4:
                globals_ = stack.pop()
            elif tag == 0x08:
                usage = value if size == 4 else (globals_[4] << 16) | value
            elif tag == 0xA0:
                page, number = usage >> 16, usage & 0xFFFF
                if depth and value == 1 and page < 0xFF00:
                    return []
                if depth == 0:
                    if page < 0xFF00 or page > 0xFFFF:
                        return []
                    collections.append({"usagePage": page, "usage": number, "type": value,
                                        "inputReports": [], "outputReports": [], "featureReports": [],
                                        "children": []})
                depth += 1
            elif tag == 0xC0:
                depth -= 1
                if depth < 0:
                    return []
            elif tag in reports and depth:
                report_id = globals_[0x84]
                report_size, report_count = globals_[0x74], globals_[0x94]
                if report_id > 255 or report_size * report_count > 65536:
                    return []
                entries = collections[-1][reports[tag]]
                report = next((r for r in entries if r["reportId"] == report_id), None)
                if report is None:
                    report = {"reportId": report_id, "items": []}
                    entries.append(report)
                report["items"].append({"reportSize": report_size, "reportCount": report_count})
            if prefix & 0x0C == 0:  # Main items consume local state.
                usage = 0
    except IndexError:
        return []
    if depth or not any((c["usagePage"], c["usage"]) in UPDATE_USAGES for c in collections):
        return []
    return collections


def report_lengths(collections: list[dict], kind: str) -> dict[int, int]:
    bits: dict[int, int] = {}
    for collection in collections:
        for report in collection[kind]:
            number = report["reportId"]
            bits[number] = bits.get(number, 0) + sum(i["reportSize"] * i["reportCount"] for i in report["items"])
    return {number: (length + 7) // 8 for number, length in bits.items() if length}


@dataclass(frozen=True)
class FirmwareInterface:
    path: Path
    usb_port: Path
    sysfs_device: Path
    product_id: int
    serial: str
    name: str
    collections: list[dict]

    def metadata(self, device_id: str) -> dict:
        return {"id": device_id, "vendorId": CORSAIR_VID, "productId": self.product_id,
                "productName": self.name, "collections": self.collections}


def scan_interfaces(sysfs: Path = SYSFS_HIDRAW, dev_dir: Path = DEV_DIR) -> list[FirmwareInterface]:
    found = []
    for node in sorted(sysfs.glob("hidraw*")):
        try:
            device = (node / "device").resolve(strict=True)
            info = _uevent(device / "uevent")
            bus, vendor, product = (int(part, 16) for part in info["HID_ID"].split(":"))
            if bus != 3 or vendor != CORSAIR_VID:
                continue
            collections = report_collections((device / "report_descriptor").read_bytes())
            if not collections:
                continue
            port = next(p for p in device.parents if (p / "idVendor").is_file()
                        and (p / "idProduct").is_file())
            if int((port / "idVendor").read_text(), 16) != vendor or int((port / "idProduct").read_text(), 16) != product:
                continue
            serial = (port / "serial").read_text().strip() if (port / "serial").exists() else info.get("HID_UNIQ", "")
            found.append(FirmwareInterface(dev_dir / node.name, port, device, product, serial,
                                           info.get("HID_NAME", "Corsair device"), collections))
        except (OSError, ValueError, KeyError, StopIteration):
            continue  # Device removed during enumeration.
    return found


def select_interface(product_id: int, serial: str) -> FirmwareInterface:
    matches = [d for d in scan_interfaces() if d.product_id == product_id]
    exact = [d for d in matches if d.serial and d.serial == serial]
    ports = {d.usb_port: d for d in (exact or matches)}
    if not ports:
        raise RuntimeError("Connect the selected device directly by USB and try again.")
    if len(ports) != 1:
        raise RuntimeError("Multiple matching USB devices are connected. Disconnect the other matching devices and try again.")
    return next(iter(ports.values()))


class FirmwareHidBridge(QObject):
    """A short-lived capability for the selected USB port, exposed to the updater page."""

    devicesChanged = Signal()
    inputReport = Signal(str, int, "QVariantList")
    reportWritten = Signal(str, str)
    transportError = Signal(str)
    # phase, percent (or -1), human-readable detail from the updater page
    updateStatus = Signal(str, int, str)
    deviceVersion = Signal(str)

    def __init__(self, target: FirmwareInterface, parent: QObject | None = None):
        super().__init__(parent)
        self._target = target
        self._devices: dict[str, FirmwareInterface] = {}
        self._open: dict[str, tuple[int, QSocketNotifier]] = {}
        # Keep disabled notifiers owned by the bridge until it is destroyed.
        self._closed_notifiers: list[QSocketNotifier] = []
        self._active = True
        # hidraw output can wait for a USB transfer; keep it off the GUI thread.
        self._writes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="firmware-hid")
        self._updating = False
        self._scan_timer = QTimer(self, interval=500)
        self._scan_timer.timeout.connect(self._scan)
        self._scan()
        self._scan_timer.start()

    def _scan(self) -> None:
        if not self._active:
            return
        found = [d for d in scan_interfaces() if d.usb_port == self._target.usb_port and
                 (self._updating or (d.product_id == self._target.product_id and d.serial == self._target.serial))]
        before = dict(self._devices)
        for key, device in before.items():
            if device not in found:
                self.closeDevice(key)
                self._devices.pop(key, None)
        for device in found:
            if device not in self._devices.values():
                self._devices[uuid4().hex] = device
        if self._devices != before:
            self.devicesChanged.emit()

    @Slot(result="QVariantList")
    def devices(self) -> list[dict]:
        return [device.metadata(key) for key, device in self._devices.items()] if self._active else []

    @Slot(str, result=str)
    def openDevice(self, key: str) -> str:
        device = self._devices.get(key)
        if not self._active or device is None:
            return "Device is no longer connected."
        if key in self._open:
            return ""
        # Recheck the sysfs identity before opening a possibly reused hidraw number.
        if device not in scan_interfaces():
            return "Device disconnected."
        try:
            fd = os.open(device.path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        except PermissionError:
            message = "USB access denied. Install the Corsair HID udev rule and reconnect the device."
            self.transportError.emit(message)
            return message
        except OSError as exc:
            return str(exc)
        if device not in scan_interfaces():
            os.close(fd)
            return "Device disconnected."
        notifier = QSocketNotifier(fd, QSocketNotifier.Type.Read, self)
        notifier.activated.connect(lambda *_: self._read(key))
        self._open[key] = fd, notifier
        return ""

    @Slot(str)
    def closeDevice(self, key: str) -> None:
        entry = self._open.pop(key, None)
        if entry:
            fd, notifier = entry
            notifier.setEnabled(False)
            notifier.activated.disconnect()
            self._closed_notifiers.append(notifier)
            os.close(fd)

    def _disconnected(self, key: str) -> None:
        self.closeDevice(key)
        self._devices.pop(key, None)
        self.devicesChanged.emit()
        self._scan()

    def _read(self, key: str) -> None:
        entry = self._open.get(key)
        if entry is None:
            return
        fd, _ = entry
        lengths = report_lengths(self._devices[key].collections, "inputReports")
        try:
            for _ in range(32):
                data = os.read(fd, max(lengths.values(), default=0) + 1)
                if not data:
                    self._disconnected(key)
                    return
                number, payload = (0, data) if 0 in lengths else (data[0], data[1:])
                if len(payload) == lengths.get(number):
                    self.inputReport.emit(key, number, list(payload))
        except BlockingIOError:
            pass
        except OSError:
            self._disconnected(key)

    @Slot(str, str, int, "QVariantList", result=str)
    def sendReport(self, request: str, key: str, number: int, data: list) -> str:
        if not self._active or key not in self._open:
            return "Device is not open."
        lengths = report_lengths(self._devices[key].collections, "outputReports")
        if number not in lengths or len(data) != lengths[number]:
            return "Invalid HID report ID or length."
        try:
            payload = bytes([number]) + bytes(data)
            # The USB device may disconnect before the worker runs. Duplicating the
            # descriptor prevents a reopened hidraw node from receiving an old write.
            fd = os.dup(self._open[key][0])
        except (OSError, ValueError, TypeError) as exc:
            return str(exc)

        def write() -> None:
            error = ""
            try:
                if os.write(fd, payload) != len(payload):
                    error = "Incomplete HID report write."
            except OSError as exc:
                error = str(exc)
            finally:
                os.close(fd)
            self.reportWritten.emit(request, error)

        self._writes.submit(write)
        return ""

    @Slot(str, int, str)
    def reportStatus(self, phase: str, percent: int, detail: str) -> None:
        if self._active:
            if phase in ("uploading", "flashing", "reconnecting"):
                self._updating = True
            self.updateStatus.emit(phase, max(-1, min(100, percent)), detail[:400])

    @Slot(str)
    def reportVersion(self, version: str) -> None:
        if self._active:
            self.deviceVersion.emit(version[:40])

    def shutdown(self) -> None:
        self._active = False
        self._scan_timer.stop()
        for key in list(self._open):
            self.closeDevice(key)
        self._devices.clear()
        self._writes.shutdown(wait=True)
