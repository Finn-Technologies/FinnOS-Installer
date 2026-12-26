import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

// Content that scrolls above a bar with the buttons.
QQC2.Page {
    id: page

    property var view
    property Item main: null
    property bool hasButtons: true
    default property alias content: column.data
    property alias buttons: buttonRow.data

    onViewChanged: Qt.callLater(focusMain)

    function focusMain() {
        // Focus falls back to the scroll area when the button that had it disappears.
        const inUse = scroll.activeFocus && ![scroll, scroll.contentItem].includes(page.Window.activeFocusItem)
        if (page.visible && main?.enabled && !inUse) main.forceActiveFocus()
    }

    background: Rectangle {
        Kirigami.Theme.colorSet: Kirigami.Theme.Window
        Kirigami.Theme.inherit: false
        color: Kirigami.Theme.backgroundColor
    }

    contentItem: QQC2.ScrollView {
        id: scroll
        implicitWidth: Kirigami.Units.gridUnit * 20
        contentWidth: availableWidth
        QQC2.ScrollBar.horizontal.policy: QQC2.ScrollBar.AlwaysOff

        Item {
            width: scroll.availableWidth
            implicitHeight: column.implicitHeight + Kirigami.Units.gridUnit * 2

            ColumnLayout {
                id: column
                anchors {
                    top: parent.top
                    topMargin: Kirigami.Units.gridUnit
                    horizontalCenter: parent.horizontalCenter
                }
                width: Math.min(parent.width - Kirigami.Units.gridUnit * 3, 800)
                spacing: Kirigami.Units.largeSpacing
            }
        }
    }

    footer: QQC2.ToolBar {
        position: QQC2.ToolBar.Footer
        visible: page.hasButtons
        padding: Kirigami.Units.largeSpacing
        contentItem: RowLayout {
            id: buttonRow
            spacing: Kirigami.Units.largeSpacing
        }
    }
}
