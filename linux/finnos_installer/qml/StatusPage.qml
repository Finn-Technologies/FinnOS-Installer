import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import "."

InstallerPage {
    id: page
    main: primary
    hasButtons: view.primary !== "" || view.secondary !== ""

    Kirigami.Icon {
        source: Icons.states[page.view.icon]
        implicitWidth: Kirigami.Units.iconSizes.huge
        implicitHeight: Kirigami.Units.iconSizes.huge
    }
    PageTitle { title: page.view.title; detail: page.view.detail }
    Notice { notice: page.view.notice }
    QQC2.ProgressBar {
        visible: installer.busy
        indeterminate: true
        Layout.fillWidth: true
        Accessible.name: "Working"
    }
    RowCard {
        visible: page.view.log !== ""
        FormCard.FormButtonDelegate {
            icon.name: Icons.names.log
            text: "Installation log"
            description: "Details of what FinnOS setup did"
            onClicked: installer.openLog(page.view.log)
        }
    }
    buttons: [
        Item { Layout.fillWidth: true },
        QQC2.Button {
            text: page.view.secondary
            visible: text !== ""
            enabled: !installer.busy
            onClicked: installer.secondary()
        },
        MainButton {
            id: primary
            text: page.view.primary
            visible: text !== ""
            enabled: !installer.busy
            onClicked: installer.primary()
        }
    ]
}
