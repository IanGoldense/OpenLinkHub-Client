import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme"
import "../components"

Popup {
    id: root
    objectName: "firmwarePopup"
    required property var backend
    readonly property var installer: backend ? backend.firmwareInstaller : null
    readonly property string step: installer ? installer.state : "idle"
    readonly property bool webActive: step === "web"
    readonly property var updates: backend ? backend.firmwareUpdates : []
    readonly property var checks: backend ? backend.firmwareChecks : []
    parent: Overlay.overlay
    x: Math.max(8, (parent.width - width) / 2)
    y: Math.max(8, (parent.height - height) / 2)
    width: webActive ? Math.min(1040, parent.width - 32) : 540
    height: webActive ? Math.min(760, parent.height - 32) : step === "idle"
        ? Math.min(520, 190 + Math.max(1, checks.length) * 82)
        : step === "confirm" ? (installer.usbAccess ? 340 : 410)
        : step === "success" ? 240 : 300
    padding: 20
    modal: true
    focus: true
    closePolicy: installer && installer.active ? Popup.NoAutoClose : Popup.CloseOnEscape
    background: Rectangle { color: Theme.panel; border.color: Theme.borderStrong; radius: Theme.radius }
    onClosed: if (installer) installer.reset()

    function openFor(serial) {
        open()
        if (serial && installer && !installer.active)
            backend.prepareFirmware(serial)
        else if (!checks.length && backend && !backend.firmwareChecking)
            backend.checkFirmware()
    }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: root.step === "success" ? (root.installer.target.status === "verify" || root.installer.target.status === "current"
                        ? "DEVICE FIRMWARE VERIFIED" : "FIRMWARE UPDATE COMPLETE")
                    : root.step === "error" || root.step === "restoreError" ? "FIRMWARE UPDATE"
                    : "DEVICE FIRMWARE"
                color: root.step === "success" ? Theme.success : Theme.accent
                font.pixelSize: Theme.fontHeader
                font.bold: true
            }
            Text {
                visible: root.step === "idle"
                text: root.updates.length ? root.updates.length + " available" : ""
                color: Theme.textDim
                font.pixelSize: Theme.fontSmall
            }
        }

        ColumnLayout {
            visible: root.step === "idle"
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 8
            Text {
                Layout.fillWidth: true
                text: root.backend && root.backend.firmwareChecking ? "Checking connected devices…"
                    : root.updates.length ? "Select a device to install its available firmware."
                    : root.checks.length ? "Select a device to check its firmware with Corsair."
                    : "No supported firmware updates found."
                color: Theme.textDim
                font.pixelSize: Theme.fontNormal
                wrapMode: Text.WordWrap
            }
            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 6
                model: root.checks
                delegate: Rectangle {
                    required property var modelData
                    width: ListView.view.width
                    height: 76
                    color: Theme.panelAlt
                    border.color: Theme.border
                    radius: Theme.radius
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 12
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                Layout.fillWidth: true
                                text: modelData.product
                                color: Theme.text
                                font.bold: true
                                font.pixelSize: Theme.fontNormal
                                elide: Text.ElideRight
                            }
                            Text {
                                text: modelData.status === "verify" ? "Verify installed version via USB"
                                    : modelData.status === "current" ? "Current " + modelData.installedVersion + " · Up to date"
                                    : "Current " + modelData.installedVersion + "   →   " + modelData.availableVersion
                                color: Theme.accent
                                font.pixelSize: Theme.fontNormal
                            }
                            Text {
                                Layout.fillWidth: true
                                text: modelData.serial + (modelData.releaseDate ? "  ·  " + modelData.releaseDate : "")
                                color: Theme.textDim
                                font.pixelSize: Theme.fontSmall
                                elide: Text.ElideRight
                            }
                        }
                        AccentButton {
                            text: modelData.status === "verify" || modelData.status === "current" ? "Verify" : "Update"
                            accent: true
                            enabled: root.installer !== null && !root.backend.firmwareChecking
                            onClicked: root.backend.prepareFirmware(modelData.serial)
                        }
                    }
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                AccentButton { text: "Close"; onClicked: root.close() }
                AccentButton {
                    text: root.backend && root.backend.firmwareChecking ? "Checking…" : "Check for updates"
                    enabled: root.backend && !root.backend.firmwareChecking
                    onClicked: root.backend.checkFirmware()
                }
            }
        }

        ColumnLayout {
            visible: root.step !== "idle"
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: root.installer && root.installer.target.product ? root.installer.target.product : ""
                color: Theme.text
                font.pixelSize: Theme.fontLarge
                font.bold: true
                elide: Text.ElideRight
            }
            Text {
                Layout.fillWidth: true
                text: {
                    const target = root.installer ? root.installer.target : null
                    if (!target || !target.availableVersion) return ""
                    if (target.status === "verify" || target.status === "current")
                        return target.installedVersion ? "Installed " + target.installedVersion
                            : "Installed firmware version needs a direct USB check"
                    return "Installed " + target.installedVersion + "   →   " + target.availableVersion
                }
                color: Theme.textDim
                font.pixelSize: Theme.fontNormal
            }
            Text {
                visible: root.step === "confirm"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: root.installer ? "Selected device " + root.installer.target.serial + "\nUSB device " + root.installer.usbDevice : ""
                color: Theme.accent
                font.pixelSize: Theme.fontNormal
            }
            Rectangle {
                visible: root.step === "confirm"
                Layout.fillWidth: true
                implicitHeight: warning.implicitHeight + 24
                color: Theme.panelAlt
                border.color: Theme.accentDim
                Text {
                    id: warning
                    anchors.fill: parent
                    anchors.margins: 12
                    text: "Confirm the USB device above, connect it directly to your PC, and close other hardware utilities. OpenLinkHub’s software-controlled lighting and cooling will pause temporarily and resume after the update. Keep the device powered and connected until the utility finishes."
                    wrapMode: Text.WordWrap
                    color: Theme.text
                    font.pixelSize: Theme.fontNormal
                }
            }
            Text {
                visible: root.step !== "confirm" || (!!root.installer && !!root.installer.message)
                Layout.fillWidth: true
                text: root.installer ? root.installer.message : ""
                color: root.step === "error" || root.step === "restoreError" || (root.webActive && root.installer.phase === "error")
                    ? Theme.danger : Theme.text
                font.pixelSize: Theme.fontNormal
                wrapMode: Text.WordWrap
            }
            Rectangle {
                id: progressBar
                readonly property bool indeterminate: root.step === "permissions" || root.step === "preparing"
                    || root.step === "restoring" || (!!root.installer && root.installer.progress < 0)
                visible: root.step === "permissions" || root.step === "preparing" || root.step === "restoring" || root.step === "success"
                    || root.webActive && ["loading", "uploading", "flashing", "reconnecting", "complete"].includes(root.installer.phase)
                Layout.fillWidth: true
                implicitHeight: 8
                color: Theme.field
                radius: Theme.radius
                Rectangle {
                    id: progressFill
                    width: progressBar.indeterminate ? parent.width
                           : parent.width * (root.installer ? Math.max(0, root.installer.progress) / 100 : 0)
                    height: parent.height
                    radius: Theme.radius
                    color: root.step === "success" ? Theme.success : Theme.accent
                    opacity: progressBar.indeterminate ? 0.55 : 1
                    SequentialAnimation on opacity {
                        running: progressBar.visible && progressBar.indeterminate
                        loops: Animation.Infinite
                        NumberAnimation { from: 0.25; to: 0.8; duration: 700 }
                        NumberAnimation { from: 0.8; to: 0.25; duration: 700 }
                        onStopped: progressFill.opacity = 1
                    }
                }
            }
            Text {
                visible: root.webActive && root.installer && root.installer.phase === "uploading" && root.installer.progress >= 0
                Layout.alignment: Qt.AlignRight
                text: root.installer ? root.installer.progress + "% transferred" : ""
                color: Theme.accent
                font.pixelSize: Theme.fontSmall
            }
            Loader {
                id: webLoader
                visible: root.webActive
                active: root.webActive
                Layout.fillWidth: true
                Layout.fillHeight: true
                onActiveChanged: if (active) setSource("../firmware/FirmwareWebView.qml", {installer: root.installer})
                onStatusChanged: if (status === Loader.Error && root.webActive)
                    root.installer.webFailed("The embedded Qt firmware runtime is unavailable.")
            }
            Item { Layout.fillHeight: true; visible: !root.webActive }
            RowLayout {
                visible: root.step === "confirm" || root.step === "error" || root.step === "success"
                    || root.step === "restoreError" || (root.webActive && root.installer.canCloseWeb)
                Layout.alignment: Qt.AlignRight
                Layout.fillHeight: false
                AccentButton {
                    visible: root.step === "confirm" || root.step === "error" || root.step === "success"
                    text: root.step === "confirm" ? "Back" : "Done"
                    onClicked: root.installer.reset()
                }
                AccentButton {
                    visible: root.step === "confirm" && root.installer.usbAccess
                    text: root.installer && (root.installer.target.status === "verify" || root.installer.target.status === "current")
                        ? "Open utility" : "Start update"
                    accent: true
                    enabled: root.backend && !root.backend.busy && !root.backend.firmwareChecking
                    onClicked: root.installer.start()
                }
                AccentButton {
                    visible: root.step === "confirm" && !root.installer.usbAccess
                    text: "Grant USB access"
                    accent: true
                    enabled: root.backend && !root.backend.busy
                    onClicked: root.installer.grantAccess()
                }
                AccentButton {
                    visible: root.webActive && root.installer.canCloseWeb
                    text: root.installer && ["complete", "current", "review"].includes(root.installer.phase) ? "Finish and verify" : "Close updater"
                    accent: true
                    onClicked: root.installer.finish()
                }
                AccentButton {
                    visible: root.step === "restoreError"
                    text: "Retry restoring OpenLinkHub"
                    accent: true
                    onClicked: root.installer.retryRestore()
                }
            }
        }
    }
}
