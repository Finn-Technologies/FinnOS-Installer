import SwiftUI

@main
struct InstallerApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel.shared

    var body: some Scene {
        Window("FinnOS Installer", id: "main") {
            RootView()
                .environmentObject(model)
                .frame(minWidth: 560, minHeight: 480)
        }
        .defaultSize(width: 860, height: 680)
        .windowToolbarStyle(.unified)
        .commands { CommandGroup(replacing: .newItem) {} }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSWindow.allowsAutomaticWindowTabbing = false
        #if DEBUG
        if let style = ProcessInfo.processInfo.environment["FINNOS_APPEARANCE"] {
            NSApp.appearance = NSAppearance(named: style == "dark" ? .darkAqua : .aqua)
            NSApp.activate(ignoringOtherApps: true)
        }
        #endif
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard AppModel.shared.isBusy else {
            AppModel.shared.cancel()
            return .terminateNow
        }
        let alert = NSAlert()
        alert.messageText = "FinnOS setup is changing the disk"
        alert.informativeText = "Wait until it is done, then quit."
        alert.runModal()
        return .terminateCancel
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Group {
            switch model.page {
            case .check: CheckPage()
            case .space: SpacePage()
            case .review: ReviewPage()
            case .progress: ProgressPage()
            case .status: StatusPage()
            }
        }
        .toolbar {
            ToolbarItem(placement: .navigation) {
                if model.page == .space || model.page == .review {
                    Button("Back", systemImage: "chevron.left", action: model.goBack)
                        .help("Back")
                }
            }
        }
        .task { await model.start() }
        .sheet(isPresented: $model.asksForPassword) { PasswordSheet() }
        .onChange(of: model.isBusy) { busy in
            // Also turns off Command-W.
            for window in NSApp.windows { window.standardWindowButton(.closeButton)?.isEnabled = !busy }
        }
    }
}
