"""Read-only firmware availability checks using Corsair's updater metadata."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

import httpx

CORSAIR_VID = 0x1B1C
CORSAIR_METADATA_BASE = "https://www.corsair.com/firmware-storage/firmware/public/"
CORSAIR_MAPPING_URL = urljoin(CORSAIR_METADATA_BASE, "mapping.json")
CORSAIR_UPDATER_URL = "https://www.corsair.com/firmware-updater/index.html#/"
_VERSION = re.compile(r"(?<!\d)v?(\d+(?:\.\d+)+)")


def _version_parts(value: Any) -> tuple[int, ...] | None:
    match = _VERSION.search(str(value or ""))
    if match is None:
        return None
    parts = tuple(int(part) for part in match.group(1).split("."))
    return parts + (0,) * max(0, 4 - len(parts))


def _latest_package(packages: Any) -> dict[str, Any] | None:
    if not isinstance(packages, dict):
        return None
    valid = [package for package in packages.values()
             if isinstance(package, dict) and _version_parts(package.get("version")) is not None]
    if not valid:
        return None
    return max(valid, key=lambda package: _version_parts(package.get("version")) or ())


class CorsairFirmwareCatalog:
    """Fetch Corsair's public updater metadata and return available updates only."""

    def __init__(self, client: httpx.Client | None = None):
        self._client = client or httpx.Client(timeout=10.0, follow_redirects=True)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _json(self, url: str) -> dict[str, Any]:
        response = self._client.get(url)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError(f"Invalid Corsair firmware metadata at {url}")
        return data

    def check(self, devices: list[dict[str, Any]]) -> list[dict[str, str]]:
        mapping = self._json(CORSAIR_MAPPING_URL).get("devices")
        if not isinstance(mapping, list):
            raise ValueError("Invalid Corsair firmware device mapping")
        by_pid = {
            int(entry["usb-pid"]): entry
            for entry in mapping
            if isinstance(entry, dict)
            and int(entry.get("usb-vid", -1)) == CORSAIR_VID
            and str(entry.get("usb-pid", "")).isdigit()
        }

        updates = []
        for device in devices:
            try:
                entry = by_pid.get(int(device.get("ProductId", 0)))
            except (TypeError, ValueError):
                continue
            if entry is None:
                continue
            installed = str(device.get("firmware") or "").strip()
            installed_version = _version_parts(installed)
            if installed_version is None:
                continue

            firmware_path = entry.get("firmware-url")
            if not isinstance(firmware_path, str) or not firmware_path:
                continue
            metadata_url = urljoin(CORSAIR_METADATA_BASE, firmware_path.lstrip("/"))
            package = _latest_package(self._json(metadata_url).get("packages"))
            if package is None:
                continue
            latest = str(package.get("version", ""))
            latest_version = _version_parts(latest)
            if latest_version is None or latest_version <= installed_version:
                continue

            updates.append({
                "serial": str(device.get("serial") or ""),
                "productId": str(entry["usb-pid"]),
                "product": str(device.get("product") or entry.get("model-name") or "Corsair device"),
                "installedVersion": installed,
                "availableVersion": latest,
                "releaseDate": str(package.get("release-date") or ""),
                "updaterUrl": CORSAIR_UPDATER_URL,
            })
        return updates
