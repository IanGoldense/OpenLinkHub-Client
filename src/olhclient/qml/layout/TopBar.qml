import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../theme"

Rectangle {
    id: root
    property var backend
    property var updater: null
    property string page: "devices"
    property bool hasConfig: false
    signal pageSelected(string page)
    implicitHeight: 40
    color: Theme.topBar

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 14
        anchors.rightMargin: 14
        spacing: 26

        Row {
            spacing: 8
            Image {
                source: "../icons/app.svg"
                sourceSize: Qt.size(22, 22)
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: root.backend ? root.backend.brand : ""
                color: Theme.text
                font.pixelSize: Theme.fontLarge
                font.bold: true
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Repeater {
            model: (root.backend && root.backend.openLinkHub
                    ? [{ page: "devices", title: "DEVICES" }, { page: "macros", title: "MACROS" },
                       { page: "profiles", title: "PROFILES" }, { page: "cluster", title: "RGB CLUSTER" }]
                    : [{ page: "devices", title: "DEVICES" }])
                   .concat(root.hasConfig ? [{ page: "config", title: "CONFIG" }] : [])
            Text {
                id: tab
                required property var modelData
                readonly property bool current: root.page === modelData.page
                text: modelData.title
                color: current || tabArea.containsMouse ? Theme.accent : Theme.textDim
                font.pixelSize: Theme.fontNormal
                Rectangle {
                    anchors.top: parent.bottom
                    anchors.topMargin: 6
                    width: parent.width
                    height: 2
                    color: Theme.accent
                    visible: tab.current
                }
                MouseArea {
                    id: tabArea
                    anchors.fill: parent
                    anchors.margins: -6
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.pageSelected(tab.modelData.page)
                }
            }
        }
        Item { Layout.fillWidth: true }
        Text {
            id: firmwareAction
            objectName: "firmwareAction"
            visible: root.backend !== null && root.backend.openLinkHub
            text: root.backend && root.backend.firmwareChecking ? "Checking firmware…"
                : root.backend && root.backend.firmwareUpdates.length
                    ? "Firmware updates (" + root.backend.firmwareUpdates.length + ")" : "Check firmware"
            color: firmwareArea.containsMouse ? Theme.accent : Theme.textDim
            font.pixelSize: Theme.fontSmall
            MouseArea {
                id: firmwareArea
                anchors.fill: parent
                anchors.margins: -6
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: firmwarePopup.open()
            }
            Dialog {
                id: firmwarePopup
                objectName: "firmwarePopup"
                parent: Overlay.overlay
                x: Math.max(8, (parent.width - width) / 2)
                y: Math.max(8, (parent.height - height) / 2)
                width: 360
                height: Math.min(340, 144 + Math.max(1,
                    root.backend ? root.backend.firmwareUpdates.length : 0) * 58)
                padding: 12
                modal: true
                focus: true
                title: root.backend && root.backend.firmwareUpdates.length
                    ? "Available device firmware" : "Device firmware"
                standardButtons: Dialog.Close
                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                background: Rectangle { color: Theme.panel; border.color: Theme.borderStrong; radius: 4 }
                contentItem: ColumnLayout {
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: root.backend && root.backend.firmwareUpdates.length
                            ? "Available device firmware" : "Device firmware"
                        color: Theme.text
                        font.pixelSize: Theme.fontNormal
                        font.bold: true
                    }
                    ListView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        model: root.backend ? root.backend.firmwareUpdates : []
                        delegate: Item {
                            required property var modelData
                            width: ListView.view.width
                            height: 54
                            Column {
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 3
                                Text {
                                    width: parent.width
                                    text: modelData.product + "  ·  " + modelData.availableVersion
                                    color: Theme.text
                                    font.pixelSize: Theme.fontNormal
                                    elide: Text.ElideRight
                                }
                                Text {
                                    width: parent.width
                                    text: "Installed " + modelData.installedVersion
                                    color: Theme.textDim
                                    font.pixelSize: Theme.fontSmall
                                }
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: root.backend && root.backend.firmwareChecking
                            ? "Checking Corsair updater metadata…"
                            : root.backend && root.backend.firmwareUpdates.length
                                ? "Open Corsair Firmware Updater"
                                : "No supported Corsair updates found"
                        color: Theme.accent
                        font.pixelSize: Theme.fontSmall
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.backend.firmwareUpdates.length)
                                    Qt.openUrlExternally(root.backend.firmwareUpdates[0].updaterUrl)
                                else
                                    root.backend.checkFirmware()
                                firmwarePopup.close()
                            }
                        }
                    }
                }
            }
        }
        Text {
            visible: root.updater !== null && root.updater.updateAvailable
            text: root.updater ? "Update " + root.updater.latestVersion + " available" : ""
            color: Theme.accent
            font.pixelSize: Theme.fontSmall
            font.underline: updateArea.containsMouse
            MouseArea {
                id: updateArea
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.updater.open()
            }
        }
        Row {
            visible: root.backend !== null && root.backend.openLinkHub
            spacing: 8
            Rectangle {
                width: 8
                height: 8
                radius: 4
                anchors.verticalCenter: parent.verticalCenter
                color: root.backend && root.backend.connected ? Theme.success : Theme.danger
            }
            Text {
                text: root.backend ? root.backend.serverUrl : ""
                color: Theme.textDim
                font.pixelSize: Theme.fontSmall
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
