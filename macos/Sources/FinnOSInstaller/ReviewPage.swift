import InstallerCore
import SwiftUI

struct ReviewPage: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        if let report = model.report, let layout = report.layout, let version = report.version, let macOS = layout.macOS {
            let chosen = SpaceLimits.bytes(model.size)
            PageLayout {
                TitledSection(name: "What changes") {
                    if let problem = model.planProblem {
                        Notice(kind: .failed, title: "This size cannot be used", message: problem)
                    }
                    RowLabel(title: "macOS", detail: "Shrinks from \(Format.size(macOS.size)) to \(Format.size(macOS.size - chosen)).\(model.isIntel ? " Setup also borrows 3 GB until FinnOS is installed." : "")",
                             symbol: "macwindow")
                    RowLabel(title: "FinnOS", detail: finnOS(version, report.downloadSize, chosen), symbol: "arrow.down.to.line")
                    RowLabel(title: "Startup",
                             detail: model.isIntel
                                 ? "FinnOS should start by default once it is installed. To choose macOS, hold Option when the Mac starts."
                                 : "FinnOS becomes the startup disk. To choose macOS, hold the power button when the Mac starts.",
                             symbol: "power")
                    if !model.isIntel {
                        RowLabel(title: "Security",
                                 detail: "You allow FinnOS once in macOS Recovery. That lowers startup security for FinnOS only. The setting for macOS stays the same.",
                                 symbol: "lock.shield")
                    }
                    if !names(layout).isEmpty {
                        RowLabel(title: "Other systems", detail: "\(names(layout)): no changes.", symbol: "square.split.2x1")
                    }
                } heading: {
                    PageHeading(title: "Review the changes",
                                detail: "You can undo everything. Removing FinnOS later gives the space back to macOS.")
                }
                Section("Before you continue") {
                    Notice(kind: .attention, title: "Back up your files first",
                           message: "Setup keeps macOS and your files, but a power cut or a failing drive during a disk change can still cause data loss.")
                    Notice(kind: .attention, title: "FinnOS on a Mac is new", message: maturity(report))
                }
            } footer: {
                Toggle("My important files are backed up", isOn: $model.agreed).toggleStyle(.checkbox)
                Spacer()
                Button("Prepare FinnOS", action: model.install)
                    .buttonStyle(.borderedProminent)
                    .disabled(!model.canPrepare)
            }
        }
    }

    private func finnOS(_ version: String, _ download: Int64, _ chosen: Int64) -> String {
        var text = "\(version) is downloaded (\(Format.size(download))) and installed in its own \(Format.size(chosen))."
        if let plan = model.plan {
            let startup = Int64(plan.stubGib * Double(1 << 30)) + plan.espMib << 20
            text += " \(Format.size(startup)) of that is for starting up."
        }
        return text
    }

    private func maturity(_ report: PreflightReport) -> String {
        if model.isIntel {
            return "An installation on a physical Intel Mac has not been verified yet. Some parts of this Mac, such as Wi-Fi or sound, may need extra steps in FinnOS or may not work."
        }
        let board = report.inspection?.boardSupport
        let start = board.map { "Support for \($0.name) is \($0.supportTier == "Supported" ? "available" : $0.supportTier.lowercased()), and an installation on a physical Mac has not been verified yet." } ?? ""
        return [start, board?.notes ?? ""].filter { !$0.isEmpty }.joined(separator: " ")
    }

    private func names(_ layout: DiskLayout) -> String {
        ListFormatter.localizedString(byJoining: layout.otherMacos + layout.others.filter { $0.kind != .efi }.map(\.name))
    }
}
