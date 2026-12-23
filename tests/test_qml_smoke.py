"""Load the real QML against a fake API and fail on any QML warning."""

import pytest

from olhclient.api.client import ApiError
from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtQuickControls2 import QQuickStyle

from olhclient.core.backend import Backend
from olhclient.core.session import QML_DIR
from olhclient.core.worker import Worker
from olhclient.devices.registry import Registry

QQuickStyle.setStyle("Basic")  # must happen before any Controls QML loads


@pytest.fixture
def ui(qtbot, fake_api):
    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    yield backend, window, warnings
    window.close()
    engine.deleteLater()


def settle(qtbot):
    qtbot.wait(50)


def test_main_window_loads_without_warnings(ui, qtbot):
    backend, window, warnings = ui
    backend.refresh()
    settle(qtbot)
    assert backend.session is not None
    assert warnings == []


def test_firmware_update_popup_opens_with_space_for_details(ui, qtbot):
    backend, window, warnings = ui
    backend.refresh()
    backend._firmware_updates = [{
        "serial": "M55-1",
        "product": "M55",
        "installedVersion": "1.5.0",
        "availableVersion": "1.6.28",
        "releaseDate": "2024-05-10",
        "updaterUrl": "https://www.corsair.com/firmware-updater/index.html#/",
    }]
    backend.firmwareUpdatesChanged.emit()
    action = window.findChild(QQuickItem, "firmwareAction")
    popup = window.findChild(QObject, "firmwarePopup")
    assert action is not None and popup is not None

    click_position = action.mapToScene(action.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=click_position)
    qtbot.wait(50)

    assert popup.property("visible")
    assert popup.property("height") >= 200
    popup_x = int(popup.property("x"))
    popup_y = int(popup.property("y"))
    popup_width = int(popup.property("width"))
    popup_height = int(popup.property("height"))
    assert 0 <= popup_x < window.width()
    assert 0 <= popup_y < window.height()
    assert popup_x + popup_width <= window.width()
    assert popup_y + popup_height <= window.height()
    image = window.grabWindow()
    assert not image.isNull()
    assert image.pixelColor(popup_x + 3, popup_y + 3) != image.pixelColor(10, 10)
    assert warnings == []


def test_firmware_dialog_confirms_physical_device(ui, qtbot, monkeypatch, tmp_path):
    from olhclient.core import firmware_install
    from olhclient.core.firmware_hid import FirmwareInterface

    backend, window, warnings = ui
    monkeypatch.setattr(backend.api, "base_url", "http://localhost:27003")
    path = tmp_path / "hidraw0"
    path.touch()
    target = FirmwareInterface(path, tmp_path / "1-2", tmp_path / "interface", 11011, "M55-1", "M55", [])
    monkeypatch.setattr(firmware_install, "select_interface", lambda *_: target)
    backend._firmware_updates = [{"serial": "M55-1", "productId": "11011", "product": "M55",
                                  "installedVersion": "1.5.0", "availableVersion": "1.6.28"}]
    backend.firmwareUpdatesChanged.emit()
    popup = window.findChild(QObject, "firmwarePopup")
    popup.openFor("M55-1")
    settle(qtbot)
    assert popup.property("visible")
    assert backend.firmwareInstaller.state == "confirm"
    assert backend.firmwareInstaller.usbAccess
    assert "M55-1" in backend.firmwareInstaller.usbDevice
    popup.close()
    settle(qtbot)
    assert backend.firmwareInstaller.state == "idle"
    assert warnings == []


def test_switch_features_and_devices(ui, qtbot):
    backend, window, warnings = ui
    backend.refresh()
    settle(qtbot)
    window.setProperty("featureId", "dpi")
    settle(qtbot)
    backend.selectDevice("SE0000000000TEST")
    settle(qtbot)
    backend.session.selectedButton = "Middle Button"  # lives on the top view
    window.setProperty("featureId", "key_remap")
    settle(qtbot)
    assert warnings == []


def test_disconnected_state(ui, qtbot, fake_api):
    from olhclient.api.client import ApiError

    backend, window, warnings = ui
    fake_api.fail_with = ApiError("Cannot reach OpenLinkHub")
    backend.refresh()
    settle(qtbot)
    assert not backend.connected
    assert warnings == []


def test_every_feature_panel_on_every_device(ui, qtbot, fake_api):
    backend, window, warnings = ui
    backend.refresh()
    settle(qtbot)
    for serial in ("RGBELITE00TEST", "SE0000000000TEST"):
        backend.selectDevice(serial)
        settle(qtbot)
        for feature in backend.session.features:
            window.setProperty("featureId", feature["id"])
            settle(qtbot)
    # writes (and a failing one) while the lighting and settings editors are shown
    session = backend.session
    window.setProperty("featureId", "lighting")
    settle(qtbot)
    session.controller("lighting").setEffect("static")
    settle(qtbot)
    profile = session.controller("lighting").effectProfile
    profile.save({**profile.values, "colors": ["#00ff00"]})
    for effect in ("gradient", "cpu-temperature", "colorwave", "probe-temperature", "rainbow"):
        profile.load(effect)
        settle(qtbot)
    fake_api.fail_with = ApiError("Unable to change")
    session.controller("lighting").setOpenRgb(True)
    fake_api.fail_with = None
    window.setProperty("featureId", "settings")
    settle(qtbot)
    session.controller("settings").apply("angleSnapping", 1)
    session.switchProfile("dbts")
    settle(qtbot)
    assert warnings == []


def test_macros_page(ui, qtbot, fake_api):
    from olhclient.api.models import MacroAction, MacroStep
    from olhclient.core.macros import action_to_qml

    backend, window, warnings = ui
    backend.refresh()
    settle(qtbot)
    window.setProperty("page", "macros")
    settle(qtbot)
    library = backend.macros
    assert library.current["name"] == "DPI"
    assert window.property("title") == "Macros — OpenLinkHub"
    actions = [MacroAction(MacroStep.KEYBOARD, command=10, hold=True), MacroAction(MacroStep.DELAY, delay=40),
               MacroAction(MacroStep.TEXT, text="gg"), MacroAction(MacroStep.MOUSE, command=91),
               MacroAction(MacroStep.MOUSE_MOVE, x=5, y=6, repeat=2)]
    library.save(1, -1, 100, [action_to_qml(a) for a in actions])
    settle(qtbot)
    assert len(library.current["actions"]) == 5
    library.create("Combo")
    settle(qtbot)
    library.deleteMacro(library.current["id"])
    fake_api.fail_with = ApiError("Cannot reach OpenLinkHub")
    backend.refresh()
    settle(qtbot)
    fake_api.fail_with = None
    window.setProperty("page", "devices")
    settle(qtbot)
    assert warnings == []


def test_receiver_page(ui, qtbot, fake_api):
    backend, window, warnings = ui
    backend.refresh()
    settle(qtbot)
    backend.selectDevice("SLIPSTREAM0TEST")
    settle(qtbot)
    assert backend.receiver is not None
    assert window.property("title").startswith("CORSAIR SLIPSTREAM WIRELESS USB Receiver")
    backend.receiver.setPollingRate(3)
    settle(qtbot)
    fake_api.fail_with = ApiError("Unable to change polling rate")
    backend.receiver.setPollingRate(1)
    fake_api.fail_with = None
    settle(qtbot)
    backend.selectDevice("SE0000000000TEST")  # back to a mouse
    settle(qtbot)
    assert backend.session is not None
    assert warnings == []


@pytest.fixture
def every_ui(qtbot, every_api):
    backend = Backend(every_api, Registry.discover(), worker=Worker(synchronous=True))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    yield backend, window, warnings
    window.close()
    engine.deleteLater()


def test_every_feature_on_every_device_kind(every_ui, qtbot, every_api):
    from tests.conftest import COMMANDER, HEADSET, KEYBOARD

    backend, window, warnings = every_ui
    every_api.unreadable["BROKEN0TEST"] = "HS80 RGB WIRELESS"
    backend.refresh()
    settle(qtbot)
    for row in range(backend.devices.count):
        backend.selectDevice(backend.devices.get(row)["serial"])
        settle(qtbot)
        for feature in backend.session.features if backend.session else []:
            window.setProperty("featureId", feature["id"])
            settle(qtbot)
    # writes while the new editors are shown
    backend.selectDevice(HEADSET)
    window.setProperty("featureId", "settings")
    settle(qtbot)
    backend.session.controller("settings").apply("sideTone", 1)
    window.setProperty("featureId", "equalizer")
    settle(qtbot)
    backend.selectDevice(COMMANDER)
    window.setProperty("featureId", "fans")
    settle(qtbot)
    backend.session.controller("fans").setSpeedProfile(-1, "Quiet")
    backend.session.controller("fans").setRgbProfile(-1, "colorshift")
    settle(qtbot)
    profile = backend.session.controller("fans").effectProfile
    profile.save({**profile.values, "colors": ["#0000ff", "#00ff00"], "speed": 2})
    backend.selectDevice(KEYBOARD)
    window.setProperty("featureId", "keyboard_keys")
    settle(qtbot)
    backend.session.controller("keyboard_keys").switchKeyboardProfile("gaming")
    settle(qtbot)
    assert warnings == []


def test_update_dialog(qtbot, fake_api, monkeypatch):
    from olhclient.core.updater import Updater

    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True))
    updater = Updater(Worker(synchronous=True))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend, "updater": updater})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    monkeypatch.setenv("FLATPAK_ID", "test")
    updater._release = {"tag_name": "v99.0.0", "html_url": "https://example.invalid", "assets": []}
    updater.open()
    for state in ("checking", "upToDate", "available", "downloading", "installing", "installed", "error"):
        updater._set_state(state, "message")
        updater._set_progress(5, 10)
        settle(qtbot)
    updater.close()
    settle(qtbot)
    window.close()
    engine.deleteLater()
    assert warnings == []


def test_keychron_keyboard(qtbot, fake_api):
    from olhclient.keychron.protocol import KeychronClient
    from tests.fake_keychron import SERIAL, FakeKeyboard, device

    keyboard = FakeKeyboard()
    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True),
                      keychron_scan=lambda: {SERIAL: device()},
                      keychron_connect=lambda d: KeychronClient(keyboard, timeout=0.01))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    window = engine.rootObjects()[0]
    backend.refresh()
    settle(qtbot)
    backend.selectDevice(SERIAL)
    settle(qtbot)
    session = backend.session
    assert window.property("title") == "Keychron V3 Ultra 8K (ANSI) — OpenLinkHub"
    for feature in session.features:
        window.setProperty("featureId", feature["id"])
        settle(qtbot)
    # writes while the editors are shown, and a failing one
    window.setProperty("featureId", "keyboard_keys")
    keys = session.controller("keyboard_keys")
    keys.setLayer(3)
    session.selectedButton = "Knob clockwise"
    settle(qtbot)
    keys.save(keys.selected["keyIndex"], 0x0106)
    window.setProperty("featureId", "lighting")
    settle(qtbot)
    session.controller("lighting").setEffect(2)
    session.controller("lighting").setColor("#3366ff")
    keyboard.silent = True
    session.controller("lighting").setBrightness(10)
    keyboard.silent = False
    window.setProperty("featureId", "settings")
    settle(qtbot)
    session.controller("settings").apply("pollingUsb", 0)
    settle(qtbot)
    backend.selectDevice("SE0000000000TEST")
    settle(qtbot)
    assert keyboard.closed
    assert warnings == []
    window.close()
    engine.deleteLater()


def test_graphics_card(qtbot, fake_api, tmp_path):
    from olhclient.gpu.device import LightingStore
    from olhclient.gpu.fusion2 import Fusion2Gpu, ModeValue
    from tests.fake_gpu import SERIAL, FakeCard, device

    card = FakeCard()
    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True),
                      gpu_scan=lambda: {SERIAL: device()}, gpu_connect=lambda d: Fusion2Gpu(card),
                      gpu_store=LightingStore(tmp_path / "gpu-lighting.json"))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    window = engine.rootObjects()[0]
    backend.refresh()
    settle(qtbot)
    backend.selectDevice(SERIAL)
    settle(qtbot)
    assert window.property("title") == "Gigabyte AORUS Radeon RX 9070 XT Elite — OpenLinkHub"
    lighting = backend.session.controller("lighting")
    window.setProperty("featureId", "lighting")
    settle(qtbot)
    # every kind of mode while the editor is shown, and a failing write
    for mode in (ModeValue.COLOR_SHIFT, ModeValue.WAVE, ModeValue.BREATHING):
        lighting.setEffect(mode)
        settle(qtbot)
    lighting.setColor(-1, "#3366ff")
    card.fail = True
    lighting.setSpeed(0)
    card.fail = False
    lighting.saveToCard()
    settle(qtbot)
    backend.selectDevice("SE0000000000TEST")
    settle(qtbot)
    assert card.closed
    assert warnings == []
    window.close()
    engine.deleteLater()


def test_opendevicehub(qtbot):
    """No OpenLinkHub at all: no macros tab, no server, a Keychron keyboard."""
    from olhclient.keychron.protocol import KeychronClient
    from tests.fake_keychron import SERIAL, FakeKeyboard, device

    keyboard = FakeKeyboard()
    found = {}
    backend = Backend(None, Registry.discover(), worker=Worker(synchronous=True), keychron_scan=lambda: dict(found),
                      keychron_connect=lambda d: KeychronClient(keyboard, timeout=0.01), brand="OpenDeviceHub")
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    window = engine.rootObjects()[0]
    backend.refresh()  # nothing plugged in yet
    settle(qtbot)
    assert window.property("title") == "OpenDeviceHub"
    found[SERIAL] = device()
    backend.refresh()
    settle(qtbot)
    assert window.property("title") == "Keychron V3 Ultra 8K (ANSI) — OpenDeviceHub"
    for feature in backend.session.features:
        window.setProperty("featureId", feature["id"])
        settle(qtbot)
    window.setProperty("page", "macros")  # not offered; must not break anything
    settle(qtbot)
    assert warnings == []
    window.close()
    engine.deleteLater()


def test_create_temperature_profile(ui, qtbot, fake_api, monkeypatch):
    from PySide6.QtCore import QObject

    backend, window, warnings = ui
    form = {"profiles": ["Quiet"], "options": {
        "sensor": [{"value": 6, "text": "External HWMON"}],
        "hwmon-probeData": [{"value": "hwmon2;temp2_input;coretemp", "text": "CPU package"}],
    }}
    writes = []
    monkeypatch.setattr(fake_api, "temperature_form", lambda: form, raising=False)
    monkeypatch.setattr(fake_api, "temperature_profile", lambda _: {"sensor": 6, "points": {}}, raising=False)
    monkeypatch.setattr(fake_api, "create_temperature_profile", writes.append, raising=False)
    backend.refresh()
    window.setProperty("page", "profiles")
    settle(qtbot)
    page = window.findChild(QObject, "temperatureForm")
    page.findChild(QObject, "profileName").setProperty("text", "Custom123")
    page.create()
    assert writes == [{"profile": "Custom123", "sensor": 6, "static": False, "linear": False,
                       "zeroRpm": False, "hwmonDeviceId": "hwmon2", "temperatureInputId": "temp2_input",
                       "hwmonDevice": "coretemp"}]
    assert warnings == []


def test_click_temperature_profile_edit_and_save_curves(ui, qtbot, fake_api, monkeypatch):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest

    backend, window, warnings = ui
    monkeypatch.setattr(fake_api, "temperature_form", lambda: {
        "profiles": ["Liquid"], "options": {}, "graphMode": True}, raising=False)
    initial = [{"x": 0, "y": 50}, {"x": 60, "y": 100}]
    monkeypatch.setattr(fake_api, "temperature_profile", lambda name: {
        "sensor": 2, "points": {"0": initial, "1": initial}}, raising=False)
    saved = []
    monkeypatch.setattr(fake_api, "save_temperature_curve", lambda *args: saved.append(args), raising=False)
    backend.refresh()
    window.setProperty("page", "profiles")
    settle(qtbot)

    def item_named(item, name):
        if item.objectName() == name:
            return item
        for child in item.childItems():
            found = item_named(child, name)
            if found is not None:
                return found

    def click(name, x=0.5, y=0.5):
        item = item_named(window.contentItem(), name)
        assert isinstance(item, QQuickItem) and item.isVisible() and item.isEnabled()
        position = item.mapToScene(QPointF(item.width() * x, item.height() * y))
        QTest.mouseClick(window, Qt.LeftButton, pos=position.toPoint())
        settle(qtbot)

    click("profileRow_Liquid")
    for kind, title in enumerate(("Pump speed", "Fan speed")):
        click(title + " plot")
        click(title + " save")
        name, index, points = saved[-1]
        assert (name, index) == ("Liquid", kind)
        assert len(points) == 3 and 0 < points[1]["x"] < 60
        assert points[0] == initial[0] and points[-1] == initial[-1]
    assert warnings == []


def test_config_page(qtbot, fake_api, tmp_path):
    from olhclient.api.client import ApiError
    from olhclient.core.config_editor import ConfigEditor

    path = tmp_path / "config.toml"
    path.write_text('base_url = "http://127.0.0.1:27003"\n')
    backend = Backend(fake_api, Registry.discover(), worker=Worker(synchronous=True))
    restarted = []
    config = ConfigEditor(path, overrides={"base_url": "--url"}, restart=lambda: restarted.append(1))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend, "config": config})
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    window = engine.rootObjects()[0]
    fake_api.fail_with = ApiError("Cannot reach OpenLinkHub")  # the tab must work while disconnected
    backend.refresh()
    window.setProperty("page", "config")
    settle(qtbot)
    assert window.property("title") == "Config — OpenLinkHub"
    def item_named(item, name):
        if item.objectName() == name and item.property("placeholderText") is not None:
            return item
        for child in item.childItems():
            found = item_named(child, name)
            if found is not None:
                return found

    field = item_named(window.contentItem(), "config_base_url")
    assert field.property("text") == "http://127.0.0.1:27003"
    config.setValue("base_url", "http://10.0.0.2:27003")
    config.setValue("check_updates", False)
    settle(qtbot)
    assert field.property("text") == "http://10.0.0.2:27003"
    config.save()
    config.useDefault("base_url")
    settle(qtbot)
    config.restart()
    assert restarted == [1]
    assert warnings == []
    window.close()
    engine.deleteLater()
