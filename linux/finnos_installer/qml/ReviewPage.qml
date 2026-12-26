import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

InstallerPage {
    id: page
    main: agreed

    PageTitle { title: page.view.title; detail: page.view.detail }
    SectionTitle { text: "What changes" }
    RowCard {
        Repeater {
            model: page.view.rows
            InfoRow {
                required property var modelData
                required property int index
                line: index > 0
                icon: modelData.icon
                title: modelData.title
                detail: modelData.detail
            }
        }
    }
    SectionTitle { text: "Before you continue" }
    Notice { notice: page.view.warning }
    buttons: [
        QQC2.CheckBox {
            id: agreed
            text: "My important files are backed up"
        },
        Item { Layout.fillWidth: true },
        MainButton {
            text: "Prepare FinnOS"
            enabled: agreed.checked
            onClicked: installer.prepare()
        }
    ]
}
