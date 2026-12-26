import AppKit
import InstallerCore

@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    enum Page: String { case check, space, review, progress, status }
    enum Stage { case preparing, permission, checking, changing }

    struct Problem: Equatable {
        let title: String
        let message: String
    }

    @Published var page = Page.check
    @Published var report: PreflightReport?
    @Published var checkProblem: String?
    @Published var size = 52
    @Published var plan: Plan?
    @Published var planProblem: String?
    @Published var agreed = false
    /// Undo removed FinnOS, but its entry in the Mac's firmware may still be there.
    @Published var entryLeft = false

    @Published var step = 0
    @Published var stage = Stage.preparing
    @Published var preparation: Preparation.Progress?
    @Published var progressProblem: Problem?
    @Published var asksForPassword = false
    @Published var isCancelling = false

    @Published var situation = Situation.notStarted
    @Published var statusProblem: Problem?
    @Published var isWorking = false
    @Published private(set) var isIntel = false
    @Published private(set) var hasT2 = false

    /// True while quitting could leave the disk half changed.
    @Published private(set) var isBusy = false

    private let tools: Tools
    private let host: Host
    private let admin: AdminSession
    private let folder: URL
    private var isFixture = false
    private var started = false
    private var work: Task<Void, Never>?
    private var prepared: Preparation.Files?
    private var preparedImage: Preparation.IntelFiles?
    private var pipe: PasswordPipe?
    private var activity: NSObjectProtocol?

    private init() {
        let resources = Bundle.main.resourceURL ?? Bundle.main.bundleURL
        let helpers = Bundle.main.bundleURL.appending(path: "Contents/Helpers/zstd")
        var paths = ToolPaths(engineFolder: resources.appending(path: "Engine"), zstd: helpers)
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        folder = caches.appending(path: "\(Bundle.main.bundleIdentifier ?? "FinnOS Installer")/Setup")
        #if DEBUG
        if let fixture = ProcessInfo.processInfo.environment["FINNOS_FIXTURE"] {
            let url = URL(fileURLWithPath: fixture)
            paths.mockHost = url.appending(path: "host.json")
            tools = Tools(paths)
            host = FixtureHost(folder: url, tools: tools)
            admin = AdminSession(paths: paths)
            isFixture = true
            return
        }
        #endif
        tools = Tools(paths)
        host = LiveHost(tools: tools)
        admin = AdminSession(paths: paths)
    }

    // MARK: Check

    func start() async {
        guard !started else { return }
        started = true
        await check()
        #if DEBUG
        await showFixturePage()
        #endif
    }

    func check() async {
        page = .check
        report = nil
        checkProblem = nil
        let facts = await host.facts()
        (isIntel, hasT2) = (!facts.appleSilicon, facts.hasT2)
        do {
            var setup: SetupReport?, inspection: Inspection?
            if facts.hasTools {
                setup = try await host.report()
                situation = Situation(setup, appleSilicon: facts.appleSilicon, started: host.startTime)
                if situation == .running { follow(); return }
                if situation != .notStarted { showStatus(); return }
                if facts.appleSilicon { inspection = try await host.inspect() }
            }
            var search = ReleaseSearch.intel(.generic)
            if facts.appleSilicon || facts.hasT2 {
                do {
                    let releases = try await host.releases()
                    search = facts.hasT2 ? ReleaseSearch(t2: releases)
                        : ReleaseSearch(releases: releases, board: inspection?.boardSlug ?? "generic")
                } catch {
                    search = .unreachable(error.localizedDescription)
                }
            }
            let result = PreflightReport(facts: facts, inspection: inspection, layout: setup?.layout, search: search)
            report = result
            if let limits = result.limits { size = limits.suggested }
        } catch {
            checkProblem = error.localizedDescription
        }
    }

    func installTools() {
        // Opens Apple's own installer for the Command Line Tools.
        _ = try? Process.run(URL(fileURLWithPath: "/usr/bin/xcode-select"), arguments: ["--install"])
    }

    // MARK: Space and review

    func goBack() {
        switch page {
        case .space: page = .check
        case .review: page = .space
        default: break
        }
    }

    func showSpace() { page = .space }

    func showReview() {
        agreed = false
        plan = nil
        planProblem = nil
        page = .review
        // The plan is about Apple's startup files. Setup on an Intel Mac checks the size itself.
        guard !isIntel else { return }
        let size = size
        Task {
            do {
                let result = try await host.plan(sizeGiB: SpaceLimits.engineSize(size))
                guard self.size == size else { return }
                plan = result
                if !result.valid { planProblem = result.errors.first ?? "The FinnOS engine refused this size." }
            } catch {
                planProblem = error.localizedDescription
            }
        }
    }

    // MARK: Install

    var canPrepare: Bool { agreed && (isIntel ? report?.image != nil : plan?.valid == true) }

    func install() {
        guard let report, let layout = report.layout, canPrepare, !isFixture else { return }
        page = .progress
        progressProblem = nil
        isCancelling = false
        step = 0
        stage = .preparing
        keepAwake(true)
        work = Task {
            defer { keepAwake(false); setBusy(false) }
            do {
                var request = AdminSession.Request()
                try await prepare(report, &request)
                let pipe = try PasswordPipe(folder: folder)
                self.pipe = pipe
                let cancel = folder.appending(path: "cancel")
                try? FileManager.default.removeItem(at: cancel)
                request.layout = layout.partitions.map(AdminSession.LayoutEntry.init)
                request.cancel = cancel.path
                request.answers = pipe.path
                stage = .permission
                let outcome = try await admin.run(
                    "install", request,
                    prompt: "FinnOS Installer wants to make space next to macOS and create the FinnOS partitions.",
                    onEvent: { self.receive($0) })
                asksForPassword = false
                if outcome.ok {
                    removeDownloads()
                    try await refresh()
                    showStatus()
                } else if outcome.changed == true {
                    try await refresh()
                    showStatus()
                } else if outcome.cancelled == true {
                    progressProblem = Problem(
                        title: isCancelling ? "Setup was cancelled" : "Permission was not given",
                        message: "Nothing on the disk has changed. The verified download is kept until you leave this page.")
                } else {
                    progressProblem = Problem(title: "FinnOS could not be prepared",
                                              message: outcome.message ?? "The disk was not changed.")
                }
            } catch {
                if Task.isCancelled { await check(); return }
                // Setup may have stopped after the first disk change, so ask the disk before saying otherwise.
                try? await refresh()
                if situation != .notStarted { showStatus(); return }
                progressProblem = Problem(title: "FinnOS could not be prepared",
                                          message: "\(error.localizedDescription) Nothing on the disk has changed.")
            }
        }
    }

    /// Downloads what this Mac needs, unless a verified copy is still here.
    private func prepare(_ report: PreflightReport, _ request: inout AdminSession.Request) async throws {
        let preparation = Preparation(tools: tools, folder: folder)
        let show: @Sendable (Preparation.Progress) -> Void = { progress in
            Task { @MainActor in self.preparation = progress }
        }
        if let image = report.image {
            if preparedImage == nil {
                self.preparation = nil
                preparedImage = try await preparation.run(image, progress: show)
            }
            request.sizeBytes = SpaceLimits.bytes(size)
            request.image = preparedImage?.image.path
            request.imageSha256 = preparedImage?.digest
        } else if let release = report.release, let board = report.inspection?.boardSlug {
            if prepared == nil {
                self.preparation = nil
                prepared = try await preparation.run(release, board: board, progress: show)
            }
            request.sizeGib = SpaceLimits.engineSize(size)
            request.rootfs = prepared?.rootfs.path
            request.bundle = prepared?.bundle.path
            request.bundleSha256 = prepared?.bundleDigest
            request.stub = prepared?.stub.path
            request.firmware = prepared?.firmware.path
        }
    }

    private nonisolated func receive(_ event: AdminSession.Event) {
        Task { @MainActor in
            switch event {
            case .checking: stage = .checking
            case .committed: setBusy(true); stage = .changing; step = 1
            case .step(let number): step = isIntel ? number : [1: 1, 2: 2, 3: 2, 4: 3, 5: 4][number] ?? step
            case .password: asksForPassword = true
            }
        }
    }

    var canCancel: Bool { (stage == .preparing || stage == .checking) && !isCancelling }

    func cancel() {
        switch stage {
        case .preparing: isCancelling = work != nil; work?.cancel()
        case .permission, .checking:
            isCancelling = true
            FileManager.default.createFile(atPath: folder.appending(path: "cancel").path, contents: nil)
        case .changing: break
        }
    }

    func leaveProgress() {
        removeDownloads()
        Task { await check() }
    }

    /// Shows a setup that is still running after the app was closed by force.
    private func follow() {
        page = .progress
        stage = .changing
        step = 1
        setBusy(true)
        let running = RunningSetup()
        pipe = PasswordPipe(existing: folder)
        work = Task {
            while situation == .running {
                running.events().forEach(receive)
                try? await Task.sleep(for: .seconds(1))
                try? await refresh()
            }
            setBusy(false)
            if situation == .notStarted { await check() } else { showStatus() }
        }
    }

    func answer(password: String) {
        asksForPassword = false
        let pipe = pipe
        Task {
            do { try await pipe?.send(password) } catch {
                statusProblem = Problem(title: "That did not work", message: error.localizedDescription)
            }
        }
    }

    // MARK: Status

    private func showStatus() {
        statusProblem = nil
        page = .status
    }

    private func refresh() async throws {
        let setup = try await host.report()
        situation = Situation(setup, appleSilicon: !isIntel, started: host.startTime)
    }

    func undo(confirmed: Bool) {
        perform("undo", confirmed: confirmed, prompt: "FinnOS Installer wants to remove the FinnOS partitions and give the space back to macOS.") {
            self.removeDownloads()
            await self.check()
        }
    }

    func finish() {
        perform("finish", confirmed: false, prompt: "FinnOS Installer wants to remove the temporary setup files and give their space back to macOS.") {
            try await self.refresh()
            self.showStatus()
        }
    }

    func keep() {
        perform("keep", confirmed: true, prompt: "FinnOS Installer wants to record that FinnOS works.") {
            try await self.refresh()
            self.showStatus()
        }
    }

    private func perform(_ action: String, confirmed: Bool, prompt: String, then next: @escaping () async throws -> Void) {
        entryLeft = false
        guard !isFixture else { return }
        statusProblem = nil
        isWorking = true
        setBusy(true)
        keepAwake(true)
        Task {
            defer { isWorking = false; setBusy(false); keepAwake(false); asksForPassword = false }
            do {
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                let pipe = try PasswordPipe(folder: folder)
                self.pipe = pipe
                var request = AdminSession.Request()
                request.confirmed = confirmed
                request.answers = pipe.path
                let outcome = try await admin.run(action, request, prompt: prompt, onEvent: { self.receive($0) })
                if outcome.cancelled == true { return }
                if outcome.unconfirmed == true { situation = .unconfirmed; return }
                guard outcome.ok else { throw InstallerError(outcome.message ?? "Setup did not say why.") }
                entryLeft = outcome.entryLeft == true
                try await next()
            } catch {
                let message = error.localizedDescription
                try? await refresh()
                statusProblem = Problem(title: "That did not work", message: message)
            }
        }
    }

    func shutDown() { ask(for: kAEShowShutdownDialog, "Shut Down") }
    func restart() { ask(for: kAEShowRestartDialog, "Restart") }

    private func ask(for dialog: OSType, _ name: String) {
        // The standard dialog, so nothing closes without the person agreeing.
        let target = NSAppleEventDescriptor(bundleIdentifier: "com.apple.loginwindow")
        let event = NSAppleEventDescriptor(
            eventClass: AEEventClass(kCoreEventClass), eventID: AEEventID(dialog), targetDescriptor: target,
            returnID: AEReturnID(kAutoGenerateReturnID), transactionID: AETransactionID(kAnyTransactionID))
        do {
            try event.sendEvent(options: .noReply, timeout: 10)
        } catch {
            statusProblem = Problem(title: "That did not work",
                                    message: "Choose Apple menu > \(name). \(error.localizedDescription)")
        }
    }

    var log: URL { AdminSession.data.appending(path: "install.log") }

    private func removeDownloads() {
        (prepared, preparedImage) = (nil, nil)
        try? FileManager.default.removeItem(at: folder)
    }

    private func setBusy(_ busy: Bool) { isBusy = busy }

    private func keepAwake(_ on: Bool) {
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = on ? ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .idleSystemSleepDisabled], reason: "Installing FinnOS") : nil
    }

    #if DEBUG
    private func showFixturePage() async {
        guard isFixture, let name = ProcessInfo.processInfo.environment["FINNOS_PAGE"] else { return }
        if name == "review" {
            showReview()
            agreed = true
        } else if name == "download" {
            page = .progress
            preparation = .downloading(received: 730_000_000, total: 2_104_000_000)
        } else if name == "copy" {
            page = .progress
            (stage, step) = (.changing, 3)
        } else if name == "removed" {
            entryLeft = true
        } else if let target = Page(rawValue: name) {
            page = target
        }
    }
    #endif
}
