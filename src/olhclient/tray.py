"""System tray icon with battery levels and a Show / Check for Updates / Quit menu."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QWindow
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from olhclient.api.models import DeviceKind
from olhclient.core.listmodel import DictListModel

#: percent at and below which a battery counts as low (the status bar turns red there too)
LOW_BATTERY = 15
AUDIO_DIR = Path(__file__).with_name("audio")
LOW_BATTERY_AUDIO = {
    DeviceKind.HEADSET.value: "headphones-low-battery.wav",
    DeviceKind.MOUSE.value: "mouse-low-battery.wav",
    DeviceKind.KEYBOARD.value: "keyboard-low-battery.wav",
}


def show_window(window: QWindow) -> None:
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.requestActivate()


def toggle_window(window: QWindow) -> None:
    # Not isActive(): clicking the tray icon may already have taken focus from the window.
    if window.isVisible() and not window.windowState() & Qt.WindowState.WindowMinimized:
        window.hide()
    else:
        show_window(window)


class TrayIcon(QSystemTrayIcon):
    """Tray icon for the main window. Closing the window hides it to the tray; Quit exits.

    The menu and the tooltip list the battery level of every device that reports one, and
    a notification tells when a battery runs low.
    """

    def __init__(self, app: QApplication, window: QWindow, check_updates: Callable[[], None] | None = None,
                 low_battery_audio: bool = False):
        super().__init__(app.windowIcon(), app)
        self.window = window
        self._title = app.applicationName()
        self._battery_actions: list[QAction] = []
        self._levels: list[tuple[str, int]] = []
        self._low: set[str] = set()  # serials already reported as low
        self._audio_enabled = False
        self._audio_effects: dict[str, QSoundEffect] = {}
        self.setLowBatteryAudio(low_battery_audio)
        self.setToolTip(self._title)
        # QMenu cannot take a non-widget parent, so the tray keeps the reference.
        self.menu = QMenu()
        self.menu.addAction("Show", lambda: show_window(window))
        self._update_action = None
        if check_updates is not None:
            self._update_action = self.menu.addAction("Check for Updates", lambda: (show_window(window), check_updates()))
        self._firmware_installer = None
        self.menu.addSeparator()
        self._quit_action = self.menu.addAction("Quit", app.quit)
        self.setContextMenu(self.menu)
        self.activated.connect(self._on_activated)

    def watch(self, devices: DictListModel) -> None:
        """Follow the battery levels of the device list (``battery`` -1: no battery)."""
        def changed(*_: object) -> None:
            self.set_batteries([(d["serial"], d["product"], d["battery"], d["kind"])
                                for d in devices.items()])

        devices.modelReset.connect(changed)
        devices.dataChanged.connect(changed)
        changed()

    def watch_firmware(self, backend) -> None:
        """Show a desktop notification when a new device firmware update is found."""
        installer = getattr(backend, "firmwareInstaller", None)
        if installer is not None:
            self._firmware_installer = installer

            def changed() -> None:
                self._quit_action.setEnabled(not installer.active)
                if self._update_action is not None:
                    self._update_action.setEnabled(not installer.active)

            installer.changed.connect(changed)
            changed()
        backend.firmwareUpdateFound.connect(
            lambda product, version: self.showMessage(
                "Device firmware update available", f"{product}: version {version} is available",
                QSystemTrayIcon.MessageIcon.Information, 10000,
            )
        )

    def set_batteries(self, devices: list[tuple[str, str, int, str]]) -> None:
        """``(serial, name, level, kind)`` per device; negative levels are left out."""
        devices = [(serial, name, level, kind) for serial, name, level, kind in devices if level >= 0]
        levels = [(name, level) for _, name, level, _ in devices]
        if levels != self._levels:
            self._levels = levels
            for action in self._battery_actions:
                self.menu.removeAction(action)
            first = self.menu.actions()[0]
            self._battery_actions = [QAction(f"{name}: {level}%", self.menu, enabled=False) for name, level in levels]
            if levels:
                self._battery_actions.append(QAction(self.menu, separator=True))
            self.menu.insertActions(first, self._battery_actions)
            self.setToolTip("\n".join([self._title, *(f"{name}: {level}%" for name, level in levels)]))

        for serial, name, level, kind in devices:
            if level > LOW_BATTERY:
                self._low.discard(serial)
            elif serial not in self._low:
                self._low.add(serial)
                self.showMessage("Battery low", f"{name} is at {level}%",
                                 QSystemTrayIcon.MessageIcon.Warning, 10000)
                effect = self._audio_effects.get(kind)
                if self._audio_enabled and effect is not None:
                    effect.play()

    def setLowBatteryAudio(self, enabled: bool) -> None:
        """Enable or disable category-specific audio warnings at runtime."""
        self._audio_enabled = bool(enabled)
        if self._audio_enabled and not self._audio_effects:
            for kind, filename in LOW_BATTERY_AUDIO.items():
                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(str(AUDIO_DIR / filename)))
                effect.setLoopCount(1)
                self._audio_effects[kind] = effect

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Handle activation events for the system tray icon."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self._firmware_installer is not None and self._firmware_installer.active:
                show_window(self.window)
            else:
                toggle_window(self.window)


def create_tray(app: QApplication, window: QWindow, check_updates: Callable[[], None] | None = None,
                devices: DictListModel | None = None, low_battery_audio: bool = False) -> TrayIcon | None:
    """Show a tray icon and keep running when the window is closed; None without a system tray."""
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    tray = TrayIcon(app, window, check_updates, low_battery_audio=low_battery_audio)
    if devices is not None:
        tray.watch(devices)
    tray.show()
    app.setQuitOnLastWindowClosed(False)
    return tray
