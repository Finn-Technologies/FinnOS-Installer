import InstallerCore
import SwiftUI

struct CheckPage: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        PageLayout {
            TitledSection {
                summary
            } heading: {
                HStack(spacing: 16) {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable().frame(width: 72, height: 72).accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Install FinnOS next to macOS").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                        Text("macOS, your apps and your files stay where they are.").foregroundStyle(.secondary)
                    }
                }
            }
            if let report = model.report {
                Section("Mac requirements") {
                    // Problems come first, so they are visible without scrolling.
                    ForEach(report.checks.filter { !$0.passed } + report.checks.filter(\.passed)) { CheckRow(check: $0) }
                }
            }
        } footer: {
            Spacer()
            if model.report?.canInstall == false || model.checkProblem != nil {
                Button("Check Again") { Task { await model.check() } }
            }
            Button("Next", action: model.showSpace)
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(model.report?.canInstall != true)
        }
    }

    @ViewBuilder private var summary: some View {
        if let problem = model.checkProblem {
            Notice(kind: .failed, title: "This Mac could not be checked", message: problem)
        } else if let report = model.report {
            if report.canInstall {
                Notice(kind: .ready, title: "This Mac is ready", message: "Next, choose how much space FinnOS gets.")
            } else if report.releaseMissing {
                Notice(kind: .attention, title: "FinnOS cannot be installed on a Mac yet",
                       message: "FinnOS has not published the files for Apple silicon. Nothing on this Mac has changed.")
            } else {
                Notice(kind: .attention, title: "This Mac is not ready yet",
                       message: "Look at the items below to continue. Nothing on this Mac has changed.")
            }
        } else {
            Notice(kind: .working, title: "Checking this Mac")
        }
    }
}

private struct CheckRow: View {
    @EnvironmentObject private var model: AppModel
    let check: Check

    var body: some View {
        Row(title: check.title, detail: check.detail, symbol: check.symbol) {
            if check.help == .installTools { Button("Install…", action: model.installTools) }
            Image(systemName: check.passed ? "checkmark.circle.fill" : "xmark.circle.fill")
                .foregroundStyle(check.passed ? .green : .red)
                .imageScale(.large)
                .accessibilityLabel(check.passed ? "Ready" : "Needs attention")
        }
    }
}
