import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import "."

InstallerPage {
    id: page
    main: next
    readonly property bool usable: !view.problem

    PageTitle { title: page.view.title; detail: page.view.detail }
    SectionTitle { text: "Disk" }
    RowCard {
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.gridUnit
            spacing: Kirigami.Units.gridUnit * 0.75
            RowLayout {
                spacing: Kirigami.Units.gridUnit * 0.75
                Kirigami.Icon {
                    source: Icons.names.disk
                    implicitWidth: Kirigami.Units.iconSizes.medium
                    implicitHeight: Kirigami.Units.iconSizes.medium
                }
                ColumnLayout {
                    spacing: 0
                    QQC2.Label { text: page.view.disk_name; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    QQC2.Label { text: page.view.disk_size; color: Kirigami.Theme.disabledTextColor }
                }
            }
            DiskBar {}
        }
    }
    Notice { notice: page.view.problem }
    SectionTitle { text: "Where the space comes from"; visible: page.view.sources.length > 0 }
    RowCard {
        visible: page.view.sources.length > 0
        Repeater {
            model: page.view.sources
            InfoRow {
                id: source
                required property var modelData
                required property int index
                line: index > 0
                icon: modelData.icon
                title: modelData.title
                detail: modelData.detail
                enabled: modelData.usable || !page.usable
                QQC2.RadioButton {
                    visible: page.usable
                    checked: source.modelData.selected
                    Accessible.name: source.title
                    onClicked: installer.chooseSource(source.index)
                }
                TapHandler {
                    enabled: page.usable
                    onTapped: installer.chooseSource(source.index)
                }
            }
        }
    }
    SectionTitle { text: "Size"; visible: page.usable }
    RowCard {
        visible: page.usable
        InfoRow {
            icon: "space"
            title: "Space for FinnOS (GB)"
            detail: page.view.range
            QQC2.Slider {
                Layout.preferredWidth: page.width < 700 ? 130 : 200
                from: page.view.minimum
                to: page.view.maximum
                stepSize: 1
                snapMode: QQC2.Slider.NoSnap
                value: installer.use.gigabytes
                onMoved: installer.chooseSize(Math.round(value))
                Accessible.name: "Space for FinnOS in gigabytes"
                // Breeze draws a tick for each step, which is a solid line with hundreds of them.
                Component.onCompleted: if (background && "activeControl" in background) background.activeControl = ""
            }
            QQC2.SpinBox {
                from: page.view.minimum
                to: page.view.maximum
                editable: true
                value: installer.use.gigabytes
                onValueModified: installer.chooseSize(value)
                Accessible.name: "Exact space for FinnOS in gigabytes"
            }
        }
        InfoRow {
            line: true
            icon: "system"
            title: installer.use.keeps_title ?? ""
            detail: installer.use.keeps_detail ?? ""
            QQC2.Label { text: installer.use.keeps ?? "" }
        }
    }
    buttons: [
        Item { Layout.fillWidth: true },
        QQC2.Button {
            text: "Check again"
            icon.name: "view-refresh"
            visible: !page.usable
            onClicked: installer.checkAgainFromSpace()
        },
        MainButton {
            id: next
            text: "Next"
            enabled: page.usable
            onClicked: installer.review()
        }
    ]
}
