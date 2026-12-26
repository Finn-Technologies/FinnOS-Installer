import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

InstallerPage {
    id: page
    main: view.problem ? again : cancel
    hasButtons: view.can_cancel || !!view.problem

    PageTitle { title: page.view.title; detail: page.view.detail }
    Notice { notice: page.view.problem }
    QQC2.ProgressBar {
        visible: !page.view.problem
        indeterminate: installer.fraction < 0
        value: Math.max(0, installer.fraction)
        Layout.fillWidth: true
        Layout.topMargin: Kirigami.Units.largeSpacing
        Layout.bottomMargin: Kirigami.Units.largeSpacing
        Accessible.name: "Progress of the current step"
    }
    RowCard {
        Repeater {
            model: page.view.rows
            InfoRow {
                required property var modelData
                required property int index
                line: index > 0
                icon: modelData.icon
                title: modelData.title
                state_: modelData.state
                stateName: modelData.state_name
            }
        }
    }
    buttons: [
        Item { Layout.fillWidth: true },
        QQC2.Button {
            id: cancel
            text: "Cancel"
            icon.name: "dialog-cancel"
            visible: page.view.can_cancel
            onClicked: {
                enabled = false
                installer.cancel()
            }
        },
        MainButton {
            id: again
            text: "Start again"
            visible: !!page.view.problem
            onClicked: installer.check()
        }
    ]
}
