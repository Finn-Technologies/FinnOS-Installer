import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.InlineMessage {
    property var notice: null

    function plain(text) {
        return text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
    }

    visible: !!notice
    Layout.fillWidth: true
    type: ({
        success: Kirigami.MessageType.Positive,
        warning: Kirigami.MessageType.Warning,
        error: Kirigami.MessageType.Error
    })[notice?.kind] ?? Kirigami.MessageType.Information
    text: !notice ? "" : `<b>${plain(notice.title)}</b>` + (notice.text ? `<br/>${plain(notice.text)}` : "")
}
