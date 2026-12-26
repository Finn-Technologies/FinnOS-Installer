import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.InlineMessage {
    property var notice: null

    visible: !!notice
    Layout.fillWidth: true
    type: ({
        success: Kirigami.MessageType.Positive,
        warning: Kirigami.MessageType.Warning,
        error: Kirigami.MessageType.Error
    })[notice?.kind] ?? Kirigami.MessageType.Information
    // Plain text, because screen readers would read the markup of rich text.
    text: notice ? [notice.title, notice.text].filter(Boolean).join("\n") : ""
}
