import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Templates as T
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Kirigami.AbstractApplicationWindow {
    id: window

    property string page: ""
    readonly property bool canGoBack: page === "space" || page === "review"

    title: "FinnOS Installer"
    width: 860
    height: 680
    minimumWidth: 560
    minimumHeight: 480
    visible: true

    function pressFocused() {
        const button = activeFocusItem as T.AbstractButton
        if (button && button.enabled && !button.checkable) button.click()
    }

    function sheet(name) {
        return { check: checkPage, space: spacePage, review: reviewPage, progress: progressPage, status: statusPage }[name]
    }

    header: QQC2.ToolBar {
        visible: window.canGoBack
        contentItem: RowLayout {
            QQC2.ToolButton {
                text: "Back"
                icon.name: "go-previous"
                onClicked: installer.back()
            }
            Item { Layout.fillWidth: true }
        }
    }

    Component { id: checkPage; CheckPage {} }
    Component { id: spacePage; SpacePage {} }
    Component { id: reviewPage; ReviewPage {} }
    Component { id: progressPage; ProgressPage {} }
    Component { id: statusPage; StatusPage {} }

    QQC2.StackView {
        id: pages
        anchors.fill: parent
    }

    Connections {
        target: installer
        function onShown(page, view, back) {
            if (page === window.page) {
                pages.currentItem.view = view
                return
            }
            const first = window.page === ""
            window.page = page
            pages.replace(null, window.sheet(page), { view: view },
                first ? QQC2.StackView.Immediate : back ? QQC2.StackView.PopTransition : QQC2.StackView.PushTransition)
        }
        function onAsked(question) {
            dialog.question = question
            dialog.open()
        }
        function onClosing() {
            window.close()
        }
    }

    onClosing: close => close.accepted = installer.mayClose()

    Shortcut {
        sequences: [StandardKey.Back]
        enabled: window.canGoBack
        onActivated: installer.back()
    }

    // Qt Quick buttons only react to Space.
    Shortcut {
        sequences: ["Return", "Enter"]
        enabled: window.activeFocusItem instanceof T.AbstractButton
        onActivated: window.pressFocused()
    }

    Kirigami.PromptDialog {
        id: dialog

        // An open dialog blocks the shortcuts of the window.
        readonly property Shortcut pressShortcut: Shortcut {
            sequences: ["Return", "Enter"]
            enabled: dialog.visible
            onActivated: window.pressFocused()
        }

        property var question: ({ title: "", text: "", action: "", destructive: false })

        title: question.title
        subtitle: question.text
        dialogType: question.destructive ? Kirigami.PromptDialog.Warning : Kirigami.PromptDialog.Information
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: Kirigami.Action {
            text: dialog.question.action
            icon.name: dialog.question.destructive ? "edit-delete" : "system-reboot"
            onTriggered: {
                dialog.close()
                installer.answer(true)
            }
        }
        onRejected: installer.answer(false)
        onOpened: {
            const cancel = standardButton(Kirigami.Dialog.Cancel)
            if (!cancel) return
            // Screen readers only read the title of the dialog and the button that has the focus.
            cancel.Accessible.description = question.text
            cancel.forceActiveFocus()
        }
    }
}
