import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import "."

ColumnLayout {
    id: bar

    spacing: Kirigami.Units.largeSpacing

    readonly property var parts: installer.use.parts
    readonly property var widths: installer.widths(parts.map(part => part.size), strip.width)

    readonly property var isNarrow: parts.map((part, index) => part.kind !== "small" && widths[index] < installer.labelWidth)

    Layout.fillWidth: true
    Accessible.role: Accessible.Graphic
    Accessible.name: installer.use.summary

    // The row is as wide as its parts, so its width must not reach the layout they are measured from.
    Item {
        id: strip
        implicitHeight: installer.barHeight
        Layout.fillWidth: true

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
                    height: installer.barHeight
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
                    QQC2.ToolTip.text: `${segment.part.name}: ${segment.part.text}`
                }
            }
        }
    }

    // Names the parts that are too narrow for their own text.
    Flow {
        id: legend
        spacing: Kirigami.Units.gridUnit
        visible: bar.isNarrow.includes(true)
        Layout.fillWidth: true
        Repeater {
            model: bar.parts.length
            RowLayout {
                id: key
                required property int index
                readonly property var part: bar.parts[index] ?? ({ kind: "small", name: "", text: "" })
                visible: bar.isNarrow[index] ?? false
                spacing: Kirigami.Units.smallSpacing
                Rectangle {
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: Kirigami.Units.iconSizes.small
                    radius: Kirigami.Units.cornerRadius
                    color: key.part.kind === "finnos" ? Kirigami.Theme.highlightColor
                        : key.part.kind === "free" ? "transparent" : Qt.alpha(Kirigami.Theme.textColor, 0.1)
                    border.width: key.part.kind === "finnos" ? 0 : 1
                    border.color: Qt.alpha(Kirigami.Theme.textColor, 0.2)
                }
                QQC2.Label {
                    text: `${key.part.name} ${key.part.text}`
                    font: Kirigami.Theme.smallFont
                }
            }
        }
    }
}
