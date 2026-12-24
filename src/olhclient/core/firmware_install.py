"""In-app firmware installation lifecycle and temporary OpenLinkHub service handoff."""
from __future__ import annotations

import ipaddress
from itertools import product
import logging
import os
import socket
import subprocess
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Property, Signal, Slot

from olhclient.api.client import ApiClient, ApiError
from olhclient.core.firmware import TRUNCATED_BUILD_PIDS, _version_parts, installed_firmware
from olhclient.core.firmware_hid import FirmwareHidBridge, FirmwareInterface, select_interface
from olhclient.core.worker import Worker

log = logging.getLogger(__name__)
OPENLINKHUB_UNITS = ("OpenLinkHub.service", "openlinkhub.service")


def local_server(url: str) -> bool:
    host = urlsplit(url).hostname
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def grant_usb_access(port: str) -> None:
    """Install the local-seat uaccess rule with the desktop's PolicyKit agent."""
    command = ["flatpak-spawn", "--host"] if os.environ.get("FLATPAK_ID") else []
    # Fixed, vendor-scoped rule. The USB path is a positional argument rather than shell code.
    script = r'''set -eu
rule=/etc/udev/rules.d/70-corsair-firmware-hidraw.rules
if [ ! -e "$rule" ]; then
    umask 022
    printf '%s\n' 'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1b1c", TAG+="uaccess"' > "$rule"
fi
udevadm control --reload-rules
udevadm trigger --action=change --subsystem-match=hidraw --parent-match="$1"
udevadm settle --timeout=10
'''
    result = subprocess.run(command + ["pkexec", "/bin/sh", "-c", script, "olh-firmware", port],
                            capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "USB access setup was declined or could not complete.")


class ServiceHandoff:
    """Stop only the local OpenLinkHub systemd units that were running, then restore them."""

    def __init__(self, url: str):
        self.url = url
        self.stopped: list[tuple[bool, str]] = []

    @staticmethod
    def systemctl(user: bool, action: str, unit: str) -> subprocess.CompletedProcess:
        command = ["flatpak-spawn", "--host"] if os.environ.get("FLATPAK_ID") else []
        command += ["systemctl", *(["--user"] if user else []), action, unit]
        return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)

    def _reachable(self) -> bool:
        url = urlsplit(self.url)
        try:
            with socket.create_connection((url.hostname, url.port or (443 if url.scheme == "https" else 80)), timeout=1):
                return True
        except OSError:
            return False

    def pause(self) -> None:
        if not local_server(self.url):
            raise RuntimeError("Firmware installation requires a local OpenLinkHub connection.")
        discovery_errors = []
        try:
            # Upstream installs OpenLinkHub.service, while some distribution
            # packages install openlinkhub.service. Check both systemd scopes.
            for user, unit in product((True, False), OPENLINKHUB_UNITS):
                try:
                    status = self.systemctl(user, "is-active", unit)
                except FileNotFoundError:
                    break  # non-systemd installations can stop their manually launched server
                if status.returncode:
                    if status.stderr.strip():
                        scope = "user" if user else "system"
                        discovery_errors.append(f"{scope} {unit}: {status.stderr.strip()}")
                    continue
                # Remember the original state before a command that could time out.
                self.stopped.append((user, unit))
                result = self.systemctl(user, "stop", unit)
                if result.returncode:
                    raise RuntimeError(result.stderr.strip() or f"Unable to pause {unit}.")
            if self._reachable():
                message = "OpenLinkHub is still reachable after checking its system and user services."
                if discovery_errors:
                    message += " Could not check service status: " + " ".join(discovery_errors)
                else:
                    message += " Check for another running OpenLinkHub instance before updating firmware."
                raise RuntimeError(message)
        except Exception:
            self.resume()
            raise

    def resume(self) -> None:
        errors = []
        for user, unit in self.stopped[:]:
            try:
                result = self.systemctl(user, "start", unit)
                if result.returncode:
                    raise RuntimeError(result.stderr.strip() or f"Could not start {unit}.")
                self.stopped.remove((user, unit))
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("Could not restart OpenLinkHub. " + " ".join(errors))


class FirmwareInstaller(QObject):
    changed = Signal()
    finished = Signal(str, bool)  # serial, independently verified

    def __init__(self, api: ApiClient, worker: Worker, parent: QObject | None = None):
        super().__init__(parent)
        self.api = api
        self.worker = worker
        self._handoff = ServiceHandoff(api.base_url)
        self._target: dict[str, str] = {}
        self._interface: FirmwareInterface | None = None
        self._bridge: FirmwareHidBridge | None = None
        self._state = "idle"
        self._phase = ""
        self._message = ""
        self._progress = -1
        self._attempted = False
        self._verify_on_close = False
        self._install_error = ""
        self._usb_access = False
        self._observed_version = ""

    @Property(str, notify=changed)
    def state(self) -> str:
        return self._state

    @Property(str, notify=changed)
    def phase(self) -> str:
        return self._phase

    @Property(str, notify=changed)
    def message(self) -> str:
        return self._message

    @Property(int, notify=changed)
    def progress(self) -> int:
        return self._progress

    @Property("QVariantMap", notify=changed)
    def target(self) -> dict:
        return dict(self._target)

    @Property(str, notify=changed)
    def usbDevice(self) -> str:
        if self._interface is None:
            return ""
        d = self._interface
        return f"{d.name} · USB {d.usb_port.name}" + (f" · {d.serial}" if d.serial else "")

    @Property(bool, notify=changed)
    def usbAccess(self) -> bool:
        return self._usb_access

    @Property("QVariant", notify=changed)
    def bridge(self):
        return self._bridge

    @Property(bool, constant=True)
    def local(self) -> bool:
        return local_server(self.api.base_url)

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return self._state in ("permissions", "preparing", "web", "restoring", "restoreError")

    @Property(bool, notify=changed)
    def canCloseWeb(self) -> bool:
        return self._state == "web" and self._phase not in ("instructions", "uploading", "flashing", "reconnecting")

    def _set(self, state: str, message: str = "") -> None:
        self._state = state
        self._message = message
        self.changed.emit()

    def prepare(self, update: dict[str, str]) -> None:
        if self.active:
            return
        self._target = dict(update)
        self._interface = None
        self._usb_access = False
        self._phase, self._progress, self._attempted = "", -1, False
        self._observed_version = ""
        try:
            if not self.local:
                raise RuntimeError("This device is managed by a remote server. Connect to local OpenLinkHub to install firmware.")
            self._interface = select_interface(int(update["productId"]), update["serial"])
            self._usb_access = os.access(self._interface.path, os.R_OK | os.W_OK)
        except (KeyError, ValueError, RuntimeError) as exc:
            self._set("error", str(exc) if not isinstance(exc, KeyError) else "Check for firmware updates again to identify this device.")
            return
        self._set("confirm", "" if self._usb_access else
                  "USB access needs to be enabled for the logged-in user. Grant access to install the Corsair HID udev rule.")

    @Slot()
    def grantAccess(self) -> None:
        if self._state != "confirm" or self._interface is None or self._usb_access or self.worker.busy:
            return
        self._set("permissions", "Requesting permission to access Corsair USB devices…")
        self.worker.submit(grant_usb_access, str(self._interface.usb_port), on_done=self._access_granted,
                           on_error=self._access_failed, owner=self)

    def _access_granted(self, _) -> None:
        self._set("confirm")
        self.prepare(self._target)
        if not self._usb_access:
            self._message = "Reconnect the USB device to apply the udev rule, then select the update again."
            self.changed.emit()

    def _access_failed(self, exc: Exception) -> None:
        self._set("confirm", f"Could not enable USB access. {exc} See the README for manual setup.")

    @Slot()
    def start(self) -> None:
        if self._state != "confirm" or self._interface is None or not self._usb_access or self.worker.busy:
            return
        self._set("preparing", "Pausing OpenLinkHub so Corsair has exclusive device access…")
        self.worker.submit(self._handoff.pause, on_done=self._paused, on_error=self._prepare_failed, owner=self)

    def _paused(self, _) -> None:
        try:
            # Confirm the selected USB device did not change while authorizing systemd.
            current = select_interface(int(self._target["productId"]), self._target["serial"])
            if (current.usb_port, current.serial) != (self._interface.usb_port, self._interface.serial):
                raise RuntimeError("The selected USB device changed. Reconnect it and try again.")
            self._bridge = FirmwareHidBridge(current, self)
            self._bridge.updateStatus.connect(self._web_status)
            self._bridge.deviceVersion.connect(self._web_version)
            self._bridge.transportError.connect(self._transport_error)
            self._phase = "loading"
            self._set("web", "Connecting to Corsair’s firmware utility…")
        except Exception as exc:
            self._prepare_failed(exc)

    def _prepare_failed(self, exc: Exception) -> None:
        log.warning("Firmware preparation failed: %s", exc)
        self._release(False, str(exc))

    def _web_status(self, phase: str, progress: int, detail: str) -> None:
        if self._state != "web" or phase not in ("ready", "instructions", "current", "blocked", "uploading", "flashing", "reconnecting", "complete", "review", "error"):
            return
        if self._phase in ("uploading", "flashing", "reconnecting") and phase in ("ready", "current", "blocked"):
            return
        if phase in ("uploading", "flashing", "reconnecting", "complete", "review", "error"):
            self._attempted = True
        if phase in ("uploading", "flashing", "reconnecting"):
            self._observed_version = ""
            self._target.pop("verifiedFirmware", None)
        self._phase, self._progress = phase, progress
        self._message = detail or "Select the connected device and follow Corsair’s update instructions."
        self.changed.emit()

    def _web_version(self, version: str) -> None:
        if self._state != "web" or self._phase not in ("ready", "current"):
            return
        # Only use the main-headset version returned from the vendor UI for the
        # affected headset family, and require a full numeric firmware version.
        if int(self._target["productId"]) not in TRUNCATED_BUILD_PIDS:
            return
        parts = version.split(".")
        if len(parts) == 3 and all(part.isascii() and part.isdecimal() for part in parts):
            self._observed_version = version
            self._target["installedVersion"] = version
            self.changed.emit()

    def _transport_error(self, message: str) -> None:
        if self.canCloseWeb:
            self._phase = "blocked"
        self._message = message
        self.changed.emit()

    @Slot(str)
    def webFailed(self, message: str) -> None:
        if self._state == "web":
            self._phase = "error"
            self._message = message
            self.changed.emit()

    @Slot()
    def finish(self) -> None:
        if not self.canCloseWeb:
            return
        verify = self._attempted or bool(self._observed_version) or self._phase in ("complete", "current")
        self._release(verify, self._message if self._phase == "error" else "")

    def _release(self, verify: bool, error: str) -> None:
        if self._bridge is not None:
            self._bridge.shutdown()
            self._bridge.deleteLater()
            self._bridge = None
        self._verify_on_close = verify
        self._install_error = error
        self._set("restoring", "Restoring OpenLinkHub" + (" and checking the installed version…" if verify else "…"))
        self.worker.submit(self._restore, verify, on_done=self._restored,
                           on_error=self._restore_failed, owner=self)

    def _restore(self, verify: bool) -> str:
        self._handoff.resume()
        if not verify:
            return ""
        target = _version_parts(self._target.get("availableVersion"))
        deadline = time.monotonic() + 35
        installed = ""
        while True:
            for fetch in (self.api.get_device, self.api.get_receiver):
                try:
                    device = fetch(self._target["serial"])
                except ApiError:
                    continue
                if str(device.get("serial") or self._target["serial"]) != self._target["serial"]:
                    continue
                reported = str(device.get("firmware") or "")
                installed = installed_firmware(int(self._target["productId"]), reported, self._observed_version)
                version = _version_parts(installed)
                if self._observed_version and installed == self._observed_version and not self._attempted:
                    return installed
                if target is not None and version is not None and version >= target:
                    return installed
            if time.monotonic() >= deadline:
                return ""
            time.sleep(2)

    def _restored(self, installed: str) -> None:
        if self._install_error:
            detail = self._install_error + (f" Installed firmware {installed} was verified by OpenLinkHub." if installed else "")
            self._set("error", detail)
        elif installed:
            self._phase, self._progress = "complete", 100
            if installed == self._observed_version:
                self._target["verifiedFirmware"] = installed
                self._set("success", f"Installed firmware {installed} verified by Corsair’s utility.")
            else:
                self._set("success", f"Installed firmware {installed} verified by OpenLinkHub.")
        elif self._verify_on_close:
            self._set("error", "The requested firmware version could not be verified. Check the device connection and its firmware before trying again.")
        else:
            self._set("idle")
        self.finished.emit(self._target.get("serial", ""), bool(installed))

    def _restore_failed(self, exc: Exception) -> None:
        self._set("restoreError", str(exc))

    @Slot()
    def retryRestore(self) -> None:
        if self._state == "restoreError":
            self._release(self._verify_on_close, self._install_error)

    @Slot()
    def reset(self) -> None:
        if not self.active:
            self._set("idle")

    def shutdown(self) -> None:
        if self._bridge is not None:
            self._bridge.shutdown()
        if self.active:
            self.worker.wait()
            try:
                self._handoff.resume()
            except Exception:
                log.exception("Could not restore OpenLinkHub on exit")
