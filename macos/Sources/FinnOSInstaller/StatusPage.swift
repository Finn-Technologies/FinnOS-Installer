import InstallerCore
import SwiftUI

struct StatusPage: View {
    @EnvironmentObject private var model: AppModel
    @State private var confirmsRemoval = false

    var body: some View {
        PageLayout {
            TitledSection(name: showsSteps ? "In macOS Recovery" : nil) {
                if case .failed(let reason) = model.situation {
                    Notice(kind: .failed, title: "Setup stopped", message: reason)
                }
                if let problem = model.statusProblem {
                    Notice(kind: .failed, title: problem.title, message: problem.message)
                }
                if model.isWorking {
                    ProgressView { Text("Working") }.progressViewStyle(.linear).labelsHidden()
                }
                if showsSteps { recoverySteps }
            } heading: {
                VStack(alignment: .leading, spacing: 10) {
                    Image(systemName: symbol.0).font(.system(size: 48)).foregroundStyle(symbol.1).accessibilityHidden(true)
                    PageHeading(title: heading, detail: detail)
                }
            }
            if FileManager.default.fileExists(atPath: model.log.path) {
                Section {
                    Row(title: "Installation log", detail: "Details of what FinnOS setup did", symbol: "doc.text") {
                        Button("Open") { NSWorkspace.shared.open(model.log) }
                    }
                }
            }
        } footer: {
            Spacer()
            buttons.disabled(model.isWorking)
        }
        .confirmationDialog("Remove FinnOS?", isPresented: $confirmsRemoval) {
            Button("Remove", role: .destructive) { model.undo(confirmed: true) }
        } message: {
            Text("FinnOS may be installed and working. Removing it deletes FinnOS and everything saved in it. macOS stays as it is.")
        }
    }

    private var showsSteps: Bool { model.situation == .waitingForRestart || model.situation == .unconfirmed }

    @ViewBuilder private var recoverySteps: some View {
        step(1, "Shut down the Mac and wait until it is off. Take a photo of these steps first.")
        step(2, "Press and hold the power button until “Loading startup options” appears.")
        step(3, "Choose Options, then Continue, and enter your macOS password if asked.")
        step(4, "In the menu bar, choose Utilities > Terminal.")
        step(5, "Type this command and press Return. Enter your password when it asks.",
             command: #"sh "/Volumes/FinnOS Stub/step2.sh""#)
        step(6, "When it says SUCCESS, type this and press Return. FinnOS starts.", command: "reboot")
    }

    private func step(_ number: Int, _ text: String, command: String? = nil) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 4) {
                Text(text)
                if let command { Text(command).font(.body.monospaced()).textSelection(.enabled) }
            }
        } icon: {
            Image(systemName: "\(number).circle").imageScale(.large)
        }
    }

    private var symbol: (String, Color) {
        switch model.situation {
        case .waitingForRestart: ("arrow.counterclockwise.circle.fill", .accentColor)
        case .installed: ("checkmark.circle.fill", .green)
        case .failed: ("xmark.octagon.fill", .red)
        default: ("exclamationmark.triangle.fill", .orange)
        }
    }

    private var heading: String {
        switch model.situation {
        case .waitingForRestart: "Restart to install FinnOS"
        case .installed: "FinnOS is installed"
        case .failed: "FinnOS was not installed"
        case .unconfirmed: "Check whether FinnOS works"
        default: "Setup was interrupted"
        }
    }

    private var detail: String {
        switch model.situation {
        case .waitingForRestart:
            "Save your work, then shut down. FinnOS starts only after you allow it in macOS Recovery, and nobody else can do that for you. To go back to macOS at any time, hold the power button when the Mac starts and choose your macOS disk."
        case .installed:
            "Hold the power button when the Mac starts to choose FinnOS or macOS. FinnOS is called FinnOS Stub there."
        case .failed:
            "macOS is still in place. Undo removes the FinnOS partitions and gives the space back to macOS."
        case .unconfirmed:
            "macOS cannot see how the Recovery step ended. Shut down, hold the power button and choose FinnOS Stub. If FinnOS starts, come back here and keep it. If it does not start, remove it to give the space back to macOS."
        default:
            "Undo removes what was prepared and gives the space back to macOS. Then you can start again."
        }
    }

    @ViewBuilder private var buttons: some View {
        switch model.situation {
        case .waitingForRestart:
            Button("Undo") { model.undo(confirmed: true) }
            Button("Shut Down…", action: model.shutDown).buttonStyle(.borderedProminent)
        case .installed:
            Button("Remove FinnOS…") { confirmsRemoval = true }
            Button("Finish") { NSApp.terminate(nil) }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
        case .unconfirmed:
            Button("Remove FinnOS…") { confirmsRemoval = true }
            Button("Keep FinnOS", action: model.keep).buttonStyle(.borderedProminent)
        default:
            Button("Undo") { model.undo(confirmed: false) }.buttonStyle(.borderedProminent)
        }
    }
}
