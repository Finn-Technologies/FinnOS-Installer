import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import "."

// A row in a card: icon, title, detail, and something at the end.
Item {
    id: row

    property string icon
    property string title
    property string detail
    property string state_
    property string stateName
    property bool line: false
    default property alias trailing: end.data

    Layout.fillWidth: true
    implicitHeight: Math.max(line_.implicitHeight + Kirigami.Units.largeSpacing * 2, Kirigami.Units.gridUnit * 3)
    Accessible.role: Accessible.ListItem
    Accessible.name: [title, stateName].filter(Boolean).join(", ")
    Accessible.description: detail

    Kirigami.Separator {
        visible: row.line
        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: Kirigami.Units.largeSpacing; rightMargin: Kirigami.Units.largeSpacing }
        opacity: 0.6
    }

    RowLayout {
        id: line_
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: Kirigami.Units.gridUnit }
        spacing: Kirigami.Units.gridUnit * 0.75

        Kirigami.Icon {
            source: Icons.name(row.icon)
            fallback: Icons.names.other
            implicitWidth: Kirigami.Units.iconSizes.smallMedium
            implicitHeight: Kirigami.Units.iconSizes.smallMedium
        }
        ColumnLayout {
            spacing: 0
            Layout.fillWidth: true
            QQC2.Label {
                text: row.title
                wrapMode: Text.Wrap
                Layout.fillWidth: true
                Accessible.ignored: true
            }
            QQC2.Label {
                text: row.detail
                visible: row.detail !== ""
                wrapMode: Text.Wrap
                color: Kirigami.Theme.disabledTextColor
                Layout.fillWidth: true
                Accessible.ignored: true
            }
        }
        RowLayout {
            id: end
            spacing: Kirigami.Units.largeSpacing
        }
        QQC2.BusyIndicator {
            visible: row.state_ === "running"
            running: visible
            implicitWidth: Kirigami.Units.iconSizes.smallMedium
            implicitHeight: Kirigami.Units.iconSizes.smallMedium
            Accessible.ignored: true
        }
        Kirigami.Icon {
            visible: row.state_ !== "" && row.state_ !== "running"
            source: Icons.states[row.state_] ?? ""
            opacity: row.state_ === "waiting" ? 0.6 : 1
            implicitWidth: Kirigami.Units.iconSizes.smallMedium
            implicitHeight: Kirigami.Units.iconSizes.smallMedium
        }
    }
}
