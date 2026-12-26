import InstallerCore
import SwiftUI

struct ProgressPage: View {
    @EnvironmentObject private var model: AppModel

    private var steps: [(String, String)] { model.isIntel ? Self.intelSteps : Self.steps }

    private static let intelSteps = [
        ("Download and verify FinnOS", "arrow.down.to.line"),
        ("Make space next to macOS", "arrow.up.left.and.arrow.down.right"),
        ("Create the FinnOS partition", "internaldrive"),
        ("Copy setup files", "doc.on.doc"),
        ("Prepare the restart", "arrow.counterclockwise"),
    ]

    private static let steps = [
        ("Download and verify FinnOS", "arrow.down.to.line"),
        ("Make space next to macOS", "arrow.up.left.and.arrow.down.right"),
        ("Create the FinnOS startup partitions", "internaldrive"),
        ("Copy FinnOS", "doc.on.doc"),
        ("Prepare the restart", "arrow.counterclockwise"),
    ]

    var body: some View {
        PageLayout {
            TitledSection {
                if let problem = model.progressProblem {
                    Notice(kind: .failed, title: problem.title, message: problem.message)
                } else {
                    bar.progressViewStyle(.linear).labelsHidden()
                }
            } heading: {
                PageHeading(title: "Preparing FinnOS", detail: model.stage == .changing
                    ? "Keep the Mac on and connected to power."
                    : "Nothing on the disk layout changes until the download is verified.")
            }
            Section {
                ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
                    Row(title: step.0, detail: index == model.step ? detail : nil, symbol: step.1) { mark(index) }
                        .frame(minHeight: 34)
                }
            }
        } footer: {
            Spacer()
            if model.progressProblem != nil {
                Button("Back to Start", action: model.leaveProgress)
                Button("Try Again", action: model.install).buttonStyle(.borderedProminent)
            } else if model.stage != .changing {
                Button("Cancel", action: model.cancel).keyboardShortcut(.cancelAction).disabled(!model.canCancel)
            } else {
                Text("Setup cannot be cancelled while the disk is changing.").foregroundStyle(.secondary)
            }
        }
    }

    private var bar: ProgressView<Text, EmptyView> {
        if model.stage == .preparing, case .downloading(let received, let total)? = model.preparation, total > 0 {
            return ProgressView(value: min(1, Double(received) / Double(total))) { Text("Downloading") }
        }
        return ProgressView { Text("Working") }
    }

    private var detail: String? {
        guard model.progressProblem == nil else { return nil }
        if model.isCancelling { return "Cancelling" }
        switch model.stage {
        case .preparing: return model.preparation?.text
        case .permission: return "Waiting for your permission"
        case .checking: return "Checking everything again before the disk changes"
        case .changing: return model.step == 3 ? "This takes several minutes" : nil
        }
    }

    @ViewBuilder private func mark(_ index: Int) -> some View {
        if index < model.step {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green).imageScale(.large).accessibilityLabel("Done")
        } else if index == model.step, model.progressProblem != nil {
            Image(systemName: "xmark.circle.fill").foregroundStyle(.red).imageScale(.large).accessibilityLabel("Stopped")
        } else if index == model.step {
            ProgressView().controlSize(.small).accessibilityLabel("In progress")
        } else {
            Image(systemName: "circle").foregroundStyle(.tertiary).imageScale(.large).accessibilityLabel("Not started")
        }
    }
}
