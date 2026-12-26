import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

InstallerPage {
    id: page
    main: next

    RowLayout {
        spacing: Kirigami.Units.gridUnit
        Layout.fillWidth: true
        Image {
            source: installer.appIcon
            sourceSize: Qt.size(144, 144)
            Layout.preferredWidth: 72
            Layout.preferredHeight: 72
            Accessible.ignored: true
        }
        PageTitle { title: page.view.title; detail: page.view.detail }
    }
    Notice { notice: page.view.summary; Layout.topMargin: Kirigami.Units.smallSpacing }
    QQC2.ProgressBar {
        visible: page.view.checking
        indeterminate: true
        Layout.fillWidth: true
        Accessible.name: "Checking this PC"
    }
    SectionTitle { text: "PC requirements"; visible: page.view.rows.length > 0 }
    RowCard {
        visible: page.view.rows.length > 0
        Repeater {
            model: page.view.rows
            InfoRow {
                required property var modelData
                required property int index
                line: index > 0
                icon: modelData.icon
                title: modelData.title
                detail: modelData.detail
                state_: modelData.state
                stateName: modelData.state_name
                QQC2.Button {
                    visible: modelData.firmware_help
                    text: "Restart to firmware settings"
                    icon.name: "system-reboot"
                    Accessible.description: modelData.detail
                    onClicked: installer.restartToFirmware()
                }
            }
        }
    }
    buttons: [
        Item { Layout.fillWidth: true },
        QQC2.Button {
            text: "Check again"
            icon.name: "view-refresh"
            visible: page.view.can_repeat
            onClicked: installer.check()
        },
        MainButton {
            id: next
            text: "Next"
            enabled: page.view.can_continue
            onClicked: installer.chooseSpace()
        }
    ]
}
