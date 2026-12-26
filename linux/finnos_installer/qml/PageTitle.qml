import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    property alias title: heading.text
    property alias detail: detailLabel.text

    spacing: Kirigami.Units.smallSpacing
    Layout.fillWidth: true

    Kirigami.Heading {
        id: heading
        level: 1
        type: Kirigami.Heading.Type.Primary
        wrapMode: Text.Wrap
        Layout.fillWidth: true
        Accessible.role: Accessible.Heading
    }
    QQC2.Label {
        id: detailLabel
        visible: text !== ""
        wrapMode: Text.Wrap
        color: Kirigami.Theme.disabledTextColor
        Layout.fillWidth: true
    }
}
