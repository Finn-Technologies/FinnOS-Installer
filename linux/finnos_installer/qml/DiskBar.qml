import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import "."

Item {
    id: bar

    readonly property var parts: installer.use.parts
    readonly property var widths: installer.widths(parts.map(part => part.size), width)

    Layout.fillWidth: true
    implicitHeight: installer.barHeight
    Accessible.role: Accessible.Graphic
    Accessible.name: installer.use.summary

    Row {
        spacing: installer.barGap
        Repeater {
            model: bar.parts.length
            Rectangle {
                id: segment

                required property int index
                readonly property var part: bar.parts[index] ?? ({ kind: "small", name: "", text: "", icon: "" })
                readonly property bool chosen: part.kind === "finnos"
                readonly property color ink: chosen ? Kirigami.Theme.highlightedTextColor : Kirigami.Theme.textColor

                width: bar.widths[index] ?? 0
                height: bar.height
                radius: Kirigami.Units.cornerRadius
                color: chosen ? Kirigami.Theme.highlightColor
                    : part.kind === "free" ? "transparent"
                    : Qt.alpha(Kirigami.Theme.textColor, part.kind === "small" ? 0.35 : 0.1)
                border.width: chosen || part.kind === "small" ? 0 : 1
                border.color: Qt.alpha(Kirigami.Theme.textColor, 0.2)
                clip: true

                RowLayout {
                    visible: segment.part.kind !== "small" && segment.width >= installer.labelWidth
                    anchors { fill: parent; leftMargin: Kirigami.Units.largeSpacing; rightMargin: Kirigami.Units.largeSpacing }
                    spacing: Kirigami.Units.largeSpacing

                    Kirigami.Icon {
                        visible: segment.part.icon !== ""
                        source: segment.part.icon ? Icons.name(segment.part.icon) : ""
                        fallback: Icons.names.other
                        color: segment.chosen ? segment.ink : "transparent"
                        isMask: segment.chosen
                        implicitWidth: Kirigami.Units.iconSizes.smallMedium
                        implicitHeight: Kirigami.Units.iconSizes.smallMedium
                    }
                    ColumnLayout {
                        spacing: 0
                        Layout.fillWidth: true
                        QQC2.Label {
                            text: segment.part.name
                            color: segment.ink
                            font.bold: true
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                            Accessible.ignored: true
                        }
                        QQC2.Label {
                            text: segment.part.text
                            color: segment.ink
                            font: Kirigami.Theme.smallFont
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                            Accessible.ignored: true
                        }
                    }
                }
                HoverHandler { id: hover }
                QQC2.ToolTip.visible: hover.hovered
                QQC2.ToolTip.delay: Kirigami.Units.toolTipDelay
                QQC2.ToolTip.text: `${part.name}: ${part.text}`
            }
        }
    }
}
