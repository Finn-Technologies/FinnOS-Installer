import InstallerCore
import SwiftUI

struct CheckPage: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        PageLayout {
            TitledSection {
                if model.entryLeft {
                    Notice(kind: .attention, title: "FinnOS was removed",
                           message: "Its startup entry can stay in this Mac’s firmware, because macOS does not let apps remove it. The entry points to a file that is gone, so it cannot start anything. If the Mac does not start macOS by itself, hold Option and choose macOS. Then select it in System Settings > General > Startup Disk.")
                }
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
                if report.needsSecuritySteps { recovery }
                Section("Mac requirements") {
                    // Problems come first, so they are visible without scrolling.
                    ForEach(report.checks.filter { !$0.passed } + report.checks.filter(\.passed)) { CheckRow(check: $0) }
                }
                if report.image?.isT2 == true { radios }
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

    private var recovery: some View {
        Section("In macOS Recovery") {
            Step(1, "Take a photo of these steps. Then restart the Mac and hold Command-R until the Apple logo appears.")
            Step(2, "Choose your user and enter your password if asked.")
            Step(3, "In the menu bar, choose Utilities > Startup Security Utility, and enter your password.")
            Step(4, "Under Secure Boot, choose No Security. macOS then starts without Apple’s signature checks. FinnOS needs this for as long as you use it.")
            Step(5, "Leave the setting for external media as it is. FinnOS starts from the internal drive.")
            Step(6, "Restart, then open this app again.")
        }
    }

    private var radios: some View {
        Section("Wi-Fi and Bluetooth") {
            Row(title: "Firmware from macOS", detail: "FinnOS needs files from this Mac for Wi-Fi and Bluetooth. The guide shows how to save them before you continue.",
                symbol: "wifi") {
                Link("Open Guide", destination: URL(string: "https://github.com/Finn-Technologies/FinnOS/blob/main/docs/apple-t2.md#wi-fi-and-bluetooth")!)
            }
        }
    }

    @ViewBuilder private var summary: some View {
        if let problem = model.checkProblem {
            Notice(kind: .failed, title: "This Mac could not be checked", message: problem)
        } else if let report = model.report {
            if report.canInstall {
                Notice(kind: .ready, title: "This Mac is ready", message: "Next, choose how much space FinnOS gets.")
            } else if report.releaseMissing {
                Notice(kind: .attention, title: "FinnOS cannot be installed on this Mac yet",
                       message: "FinnOS has not published \(model.hasT2 ? "an image for Macs with a T2 chip" : "the files for Apple silicon"). Nothing on this Mac has changed.")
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
