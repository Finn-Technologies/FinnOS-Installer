import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

QQC2.Button {
    highlighted: true
    Accessible.defaultButton: true
    implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, Kirigami.Units.gridUnit * 6)
    Keys.onReturnPressed: clicked()
    Keys.onEnterPressed: clicked()
}
