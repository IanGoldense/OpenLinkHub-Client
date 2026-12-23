import QtQuick
import QtQuick.Layouts
import "../theme"

Rectangle {
    id: root
    property var backend
    readonly property var session: backend ? backend.session : null
    signal firmwareRequested(string serial)
    readonly property var firmwareUpdate: backend ? backend.firmwareUpdates.find(item => item.serial === backend.selectedSerial) : null
    implicitHeight: 28
    color: Theme.topBar

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 14
        anchors.rightMargin: 14
        spacing: 18

        Text {
            Layout.fillWidth: true
            text: root.backend ? root.backend.status : ""
            color: Theme.textDim
            font.pixelSize: Theme.fontSmall
            elide: Text.ElideRight
        }
        Text {
            visible: root.backend && root.backend.busy
            text: "Working…"
            color: Theme.accent
            font.pixelSize: Theme.fontSmall
        }
        Text {
            visible: !!root.firmwareUpdate
            text: root.firmwareUpdate ? "Firmware " + root.firmwareUpdate.availableVersion + " available" : ""
            color: Theme.accent
            font.pixelSize: Theme.fontSmall
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.firmwareRequested(root.firmwareUpdate.serial)
            }
        }
        Text {
            visible: root.session !== null
            text: !root.session ? "" : root.session.connectionMode ? root.session.product + "  ·  " + root.session.connectionMode
                                                                   : root.session.product
            color: Theme.textDim
            font.pixelSize: Theme.fontSmall
        }
        Row {
            visible: root.session !== null && root.session.battery >= 0
            spacing: 4
            Image {
                source: root.session && root.session.charging ? "../icons/battery-charging.svg" : "../icons/battery.svg"
                sourceSize: Qt.size(16, 16)
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: root.session ? root.session.battery + "%" : ""
                color: root.session && root.session.battery <= 15 ? Theme.danger : Theme.text
                font.pixelSize: Theme.fontSmall
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
