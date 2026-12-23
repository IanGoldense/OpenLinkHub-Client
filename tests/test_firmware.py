import httpx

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
                "old": {"version": "1.5.0", "release-date": "2023-01-01"},
                "new": {"version": "1.6.28", "release-date": "2024-05-10"},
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
        "product": "M55",
        "installedVersion": "v1.5.0",
        "availableVersion": "1.6.28",
        "releaseDate": "2024-05-10",
        "updaterUrl": "https://www.corsair.com/firmware-updater/index.html#/devices",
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
                "newer-date": {"version": "1.9.0", "release-date": "2025-01-01"},
                "higher-version": {"version": "2.0.0", "release-date": "2024-01-01"},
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
                "updaterUrl": "https://www.corsair.com/firmware-updater/index.html#/devices",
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