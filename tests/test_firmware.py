import httpx
import pytest

from olhclient.core.backend import Backend
from olhclient.core.firmware import CORSAIR_MAPPING_URL, CorsairFirmwareCatalog
from olhclient.core.worker import Worker
from olhclient.devices.registry import Registry


def test_corsair_catalog_reports_only_newer_matching_firmware():
    responses = {
        CORSAIR_MAPPING_URL: {
            "devices": [
                {"usb-vid": 6940, "usb-pid": 11011, "model-name": "M55",
                 "firmware-url": "/fw/m55.json"},
                {"usb-vid": 4660, "usb-pid": 11011, "model-name": "Other",
                 "firmware-url": "/fw/other.json"},
            ]
        },
        "https://www.corsair.com/firmware-storage/firmware/public/fw/m55.json": {
            "packages": {
                "old": {"version": "1.0", "provides": {"application": "1.5.0"}, "release-date": "2023-01-01"},
                "new": {"version": "2.0", "provides": {"application": "1.6.28"}, "release-date": "2024-05-10"},
            }
        },
    }
    requested = []

    def respond(request):
        requested.append(str(request.url))
        return httpx.Response(200, json=responses[str(request.url)])

    client = httpx.Client(transport=httpx.MockTransport(respond))
    catalog = CorsairFirmwareCatalog(client)
    updates = catalog.check([
        {"serial": "M55-1", "ProductId": 11011, "product": "M55", "firmware": "v1.5.0"},
        {"serial": "M55-2", "ProductId": 11011, "product": "M55", "firmware": "1.6.28"},
        {"serial": "other", "ProductId": 9999, "product": "Unknown", "firmware": "1.0"},
        {"serial": "unknown", "ProductId": 11011, "product": "M55", "firmware": "Unknown"},
    ])

    assert updates == [{
        "serial": "M55-1",
        "productId": "11011",
        "product": "M55",
        "installedVersion": "v1.5.0",
        "availableVersion": "1.6.28",
        "releaseDate": "2024-05-10",
        "updaterUrl": "https://www.corsair.com/firmware-updater/index.html#/",
    }]
    assert requested == [
        CORSAIR_MAPPING_URL,
        "https://www.corsair.com/firmware-storage/firmware/public/fw/m55.json",
        "https://www.corsair.com/firmware-storage/firmware/public/fw/m55.json",
    ]
    client.close()


def test_corsair_catalog_chooses_highest_version_not_latest_date():
    responses = {
        CORSAIR_MAPPING_URL: {
            "devices": [{"usb-vid": 6940, "usb-pid": 11011, "model-name": "M55",
                         "firmware-url": "/fw/m55.json"}]
        },
        "https://www.corsair.com/firmware-storage/firmware/public/fw/m55.json": {
            "packages": {
                "newer-date": {"version": "1.0", "provides": {"application": "1.9.0"}, "release-date": "2025-01-01"},
                "higher-version": {"version": "2.0", "provides": {"application": "2.0.0"}, "release-date": "2024-01-01"},
            }
        },
    }
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=responses[str(request.url)])
    ))
    updates = CorsairFirmwareCatalog(client).check([
        {"ProductId": 11011, "firmware": "1.9.0"},
    ])

    assert updates[0]["availableVersion"] == "2.0.0"
    client.close()


def test_corsair_catalog_uses_application_version_and_requires_full_headset_build():
    from olhclient.core.firmware import installed_firmware

    responses = {
        CORSAIR_MAPPING_URL: {"devices": [
            {"usb-vid": 6940, "usb-pid": 10752, "firmware-url": "/fw/headset.json"},
            {"usb-vid": 6940, "usb-pid": 11011, "firmware-url": "/fw/mouse.json"},
        ]},
        "https://www.corsair.com/firmware-storage/firmware/public/fw/headset.json": {
            "packages": {"main": {
                "version": "1.0", "provides": {
                    "application": "0.36.446", "secondary-application": "0.36.446",
                },
            }},
        },
        "https://www.corsair.com/firmware-storage/firmware/public/fw/mouse.json": {
            "packages": {
                "main": {"version": "2.0", "provides": {"application": "1.6.28"}},
                "old": {"version": "1.0", "provides": {"application": "1.5.0"}},
                "boot": {"version": "9.0", "provides": {"bootloader": "9.0.0"}},
                "no-application": {"version": "10.0"},
            },
        },
    }
    headset = {"serial": "headset", "ProductId": 10752, "firmware": "0.37.237"}
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=responses[str(request.url)])
    )) as client:
        catalog = CorsairFirmwareCatalog(client)
        check, mouse = catalog.check([
            headset, {"ProductId": 11011, "firmware": "1.5.0"},
        ])
        assert check["status"] == "verify" and check["installedVersion"] == ""
        assert check["availableVersion"] == "0.36.446"
        assert mouse["availableVersion"] == "1.6.28"
        [check] = catalog.check([{**headset, "verifiedFirmware": "0.37.493"}])
        assert check["status"] == "current" and check["installedVersion"] == "0.37.493"
        [check] = catalog.check([{**headset, "verifiedFirmware": "0.37.494"}])
        assert check["status"] == "verify"
        assert not catalog.check([{**headset, "firmware": "0.37.493"}])
    assert installed_firmware(10752, "0.37.237", "0.37.493") == "0.37.493"
    assert installed_firmware(10752, "0.37.236", "0.37.493") == ""


def test_backend_checks_after_first_device_poll(qapp, fake_api):
    class Catalog:
        def __init__(self):
            self.devices = None
            self.closed = False

        def check(self, devices):
            self.devices = devices
            return [{
                "serial": "M55-1",
                "product": "M55",
                "installedVersion": "1.5.0",
                "availableVersion": "1.6.28",
                "releaseDate": "2024-05-10",
                "updaterUrl": "https://www.corsair.com/firmware-updater/index.html#/",
            }]

        def close(self):
            self.closed = True

    catalog = Catalog()
    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True),
                      firmware_catalog=catalog)
    backend.refresh()

    assert catalog.devices
    assert all("ProductId" in device and "firmware" in device for device in catalog.devices)
    assert any(device["serial"] == "SLIPSTREAM0TEST" for device in catalog.devices)
    assert backend.firmwareUpdates[0]["availableVersion"] == "1.6.28"
    backend.close()
    assert catalog.closed


def test_headset_verification_is_not_an_update_notification(qapp, every_api):
    headset = next(device for device in every_api.devices.values() if device["ProductId"] == 10752)
    headset["firmware"] = "0.37.237"
    serial = headset["serial"]
    responses = {
        CORSAIR_MAPPING_URL: {"devices": [
            {"usb-vid": 6940, "usb-pid": 10752, "firmware-url": "/fw/headset.json"},
        ]},
        "https://www.corsair.com/firmware-storage/firmware/public/fw/headset.json": {
            "packages": {"main": {"version": "1.0", "provides": {"application": "0.36.446"}}},
        },
    }
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=responses[str(request.url)])
    )) as client:
        backend = Backend(every_api, Registry.discover(), worker=Worker(synchronous=True),
                          firmware_catalog=CorsairFirmwareCatalog(client))
        found = []
        backend.firmwareUpdateFound.connect(lambda *args: found.append(args))
        backend.refresh()
        backend.selectDevice(serial)
        assert backend.session.firmware == "unverified"
        assert not backend.firmwareUpdates and not found
        [check] = backend.firmwareChecks
        assert check["status"] == "verify"

        backend.firmwareInstaller._target = {**check, "verifiedFirmware": "0.37.493"}
        backend.firmwareInstaller.finished.emit(serial, True)
        backend.selectDevice(serial)
        assert backend.session.firmware == "0.37.493"
        [check] = backend.firmwareChecks
        assert check["status"] == "current"
        assert not backend.firmwareUpdates and not found
        backend.close()


def test_webhid_descriptor_and_protected_collections():
    from olhclient.core.firmware_hid import report_collections, report_lengths

    # Vendor collection, report ID 7, 64-byte input/output reports.
    vendor = bytes.fromhex("06 42 ff 09 01 a1 01 85 07 75 08 95 40 81 02 91 02 c0")
    collections = report_collections(vendor)
    assert collections[0]["usagePage"] == 0xFF42
    assert report_lengths(collections, "inputReports") == {7: 64}
    assert report_lengths(collections, "outputReports") == {7: 64}
    # A mixed interface containing a protected keyboard collection is never exposed.
    keyboard = bytes.fromhex("05 01 09 06 a1 01 75 08 95 08 81 02 c0")
    assert report_collections(vendor + keyboard) == []
    assert report_collections(vendor[:-1]) == []


def _firmware_interface(tmp_path, port="1-2", product_id=11011, serial="M55-1", numbered=True):
    from olhclient.core.firmware_hid import FirmwareInterface, report_collections

    report_id = "85 07 " if numbered else ""
    descriptor = bytes.fromhex(f"06 42 ff 09 01 a1 01 {report_id}75 08 95 04 81 02 91 02 c0")
    path = tmp_path / (port + "-hidraw")
    path.touch()
    return FirmwareInterface(path, tmp_path / port, tmp_path / (port + "-interface"), product_id,
                             serial, "M55", report_collections(descriptor))


def test_webhid_scoped_to_selected_port_and_handles_reconnection(qapp, monkeypatch, tmp_path):
    from olhclient.core import firmware_hid

    selected = _firmware_interface(tmp_path)
    other = _firmware_interface(tmp_path, port="1-3", serial="M55-2")
    connected = [selected, other]
    monkeypatch.setattr(firmware_hid, "scan_interfaces", lambda: list(connected))
    assert firmware_hid.select_interface(11011, "M55-1") == selected
    with pytest.raises(RuntimeError, match="Multiple"):
        firmware_hid.select_interface(11011, "unknown")
    bridge = firmware_hid.FirmwareHidBridge(selected)
    try:
        first, = bridge.devices()
        bridge.reportStatus("uploading", 30, "Uploading")
        connected[:] = [other]
        bridge._scan()
        assert bridge.devices() == []
        bootloader = _firmware_interface(tmp_path, product_id=11012, serial="")
        connected.append(bootloader)
        bridge._scan()
        second, = bridge.devices()
        assert second["productId"] == 11012
        assert second["id"] != first["id"]
        assert bridge.openDevice(first["id"])
    finally:
        bridge.shutdown()
    assert bridge.devices() == []


def test_webhid_transfers_numbered_and_unnumbered_reports(qtbot, monkeypatch, tmp_path):
    import os
    import socket
    from olhclient.core import firmware_hid

    for numbered in (True, False):
        target = _firmware_interface(tmp_path, numbered=numbered)
        monkeypatch.setattr(firmware_hid, "scan_interfaces", lambda: [target])
        device, peer = socket.socketpair()
        with device, peer, monkeypatch.context() as patch:
            device.setblocking(False)
            patch.setattr(firmware_hid.os, "open", lambda *_: os.dup(device.fileno()))
            bridge = firmware_hid.FirmwareHidBridge(target)
            try:
                key = bridge.devices()[0]["id"]
                assert bridge.openDevice(key) == ""
                report_id = 7 if numbered else 0
                assert bridge.sendReport("invalid", key, report_id, [1])
                with qtbot.waitSignal(bridge.reportWritten, timeout=2000) as written:
                    assert bridge.sendReport("request", key, report_id, [1, 2, 3, 4]) == ""
                assert written.args == ["request", ""]
                assert peer.recv(5) == bytes([report_id, 1, 2, 3, 4])
                with qtbot.waitSignal(bridge.inputReport, timeout=2000) as received:
                    os.write(peer.fileno(), (bytes([report_id]) if numbered else b"") + b"abcd")
                assert received.args == [key, report_id, list(b"abcd")]
            finally:
                bridge.shutdown()


def test_installation_restores_service_and_verifies_version(qapp, monkeypatch, tmp_path):
    from olhclient.core import firmware_hid, firmware_install

    class Api:
        base_url = "http://localhost:27003"

        def get_device(self, serial):
            return {"serial": serial, "firmware": "1.6.28"}

        get_receiver = get_device

    target = _firmware_interface(tmp_path)
    monkeypatch.setattr(firmware_hid, "scan_interfaces", lambda: [target])
    installer = firmware_install.FirmwareInstaller(Api(), Worker(synchronous=True))
    handoff = []
    monkeypatch.setattr(installer._handoff, "pause", lambda: handoff.append("pause"))
    monkeypatch.setattr(installer._handoff, "resume", lambda: handoff.append("resume"))
    done = []
    installer.finished.connect(lambda serial, verified: done.append((serial, verified)))
    installer.prepare({"serial": "M55-1", "productId": "11011", "product": "M55",
                       "installedVersion": "1.5.0", "availableVersion": "1.6.28"})
    assert installer.state == "confirm"
    installer.start()
    assert installer.state == "web" and installer.active
    installer.bridge.reportStatus("uploading", 52, "Transferring firmware")
    assert installer.progress == 52 and not installer.canCloseWeb
    installer.finish()  # Closing is refused during transfer.
    assert handoff == ["pause"]
    installer.bridge.reportStatus("flashing", -1, "Flashing")
    assert not installer.canCloseWeb
    installer.bridge.reportStatus("complete", 100, "Complete")
    assert installer.canCloseWeb
    installer.finish()
    assert handoff == ["pause", "resume"]
    assert installer.state == "success" and not installer.active
    assert done == [("M55-1", True)]


def test_headset_verification_uses_corsair_version(qapp, monkeypatch, tmp_path):
    from olhclient.core import firmware_hid, firmware_install

    class Api:
        base_url = "http://localhost:27003"

        def get_device(self, serial):
            return {"serial": serial, "firmware": "0.37.237"}

        get_receiver = get_device

    target = _firmware_interface(tmp_path, product_id=10752, serial="headset")
    monkeypatch.setattr(firmware_hid, "scan_interfaces", lambda: [target])
    installer = firmware_install.FirmwareInstaller(Api(), Worker(synchronous=True))
    monkeypatch.setattr(installer._handoff, "pause", lambda: None)
    monkeypatch.setattr(installer._handoff, "resume", lambda: None)
    installer.prepare({"serial": "headset", "productId": "10752", "status": "verify",
                       "installedVersion": "", "availableVersion": "0.36.446"})
    installer.start()
    installer.bridge.reportStatus("current", -1, "Up to date")
    installer.bridge.reportVersion("0.37.493")
    assert installer.target["installedVersion"] == "0.37.493"
    installer.finish()
    assert installer.state == "success"
    assert installer.target["verifiedFirmware"] == "0.37.493"
    assert "verified by Corsair" in installer.message


@pytest.mark.parametrize("active_user,active_unit", [
    (False, "openlinkhub.service"),
    (False, "OpenLinkHub.service"),
    (True, "openlinkhub.service"),
    (True, "OpenLinkHub.service"),
])
def test_service_handoff_restores_only_running_units(monkeypatch, active_user, active_unit):
    from subprocess import CompletedProcess
    from olhclient.core.firmware_install import ServiceHandoff

    handoff = ServiceHandoff("http://127.0.0.1:27003")
    calls = []
    active = (active_user, active_unit)
    running = {active}

    def systemctl(user, action, unit):
        calls.append((user, action, unit))
        service = (user, unit)
        if action == "is-active":
            return CompletedProcess([], 0 if service in running else 3, "", "")
        if action == "stop":
            running.remove(service)
        else:
            running.add(service)
        return CompletedProcess([], 0, "", "")

    monkeypatch.setattr(handoff, "systemctl", systemctl)
    monkeypatch.setattr(handoff, "_reachable", lambda: bool(running))
    handoff.pause()
    assert not running
    assert handoff.stopped == [active]
    handoff.resume()
    assert [call for call in calls if call[1] == "is-active"] == [
        (True, "is-active", "OpenLinkHub.service"), (True, "is-active", "openlinkhub.service"),
        (False, "is-active", "OpenLinkHub.service"), (False, "is-active", "openlinkhub.service"),
    ]
    assert [call for call in calls if call[1] != "is-active"] == [
        (active_user, "stop", active_unit), (active_user, "start", active_unit),
    ]
    assert running == {active}
    assert not handoff.stopped


def test_service_handoff_restores_lowercase_service_if_server_remains_reachable(monkeypatch):
    from subprocess import CompletedProcess
    from olhclient.core.firmware_install import ServiceHandoff

    handoff = ServiceHandoff("http://127.0.0.1:27003")
    calls = []

    def systemctl(user, action, unit):
        if action == "is-active":
            return CompletedProcess([], 0 if not user and unit == "openlinkhub.service" else 3, "", "")
        calls.append((user, action, unit))
        return CompletedProcess([], 0, "", "")

    monkeypatch.setattr(handoff, "systemctl", systemctl)
    monkeypatch.setattr(handoff, "_reachable", lambda: True)
    with pytest.raises(RuntimeError, match="still reachable"):
        handoff.pause()
    assert calls == [(False, "stop", "openlinkhub.service"), (False, "start", "openlinkhub.service")]
    assert not handoff.stopped


def test_usb_access_is_requested_before_service_handoff(qapp, monkeypatch, tmp_path):
    from olhclient.core import firmware_hid, firmware_install

    class Api:
        base_url = "http://localhost:27003"

    target = _firmware_interface(tmp_path)
    allowed = False
    original_access = firmware_install.os.access
    monkeypatch.setattr(firmware_install.os, "access",
                        lambda path, mode: allowed if path == target.path else original_access(path, mode))
    monkeypatch.setattr(firmware_hid, "scan_interfaces", lambda: [target])
    installer = firmware_install.FirmwareInstaller(Api(), Worker(synchronous=True))
    requests = []

    def grant(port):
        nonlocal allowed
        requests.append(port)
        allowed = True

    monkeypatch.setattr(firmware_install, "grant_usb_access", grant)
    installer.prepare({"serial": "M55-1", "productId": "11011", "product": "M55"})
    assert installer.state == "confirm" and not installer.usbAccess
    installer.start()
    assert installer.state == "confirm" and not requests
    installer.grantAccess()
    assert requests == [str(target.usb_port)]
    assert installer.state == "confirm" and installer.usbAccess
