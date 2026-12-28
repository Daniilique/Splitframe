// Splitframe.app: the menu bar icon. It runs the host (Python, inside the app) and shows what that asks for.
// splitframe_mac_tray.py has the other side and describes the messages.

import AppKit
import ServiceManagement
import UserNotifications

/// The host's folder inside the app; nil when this program isn't in an app (run from source).
func bundledHost() -> URL? {
    guard Bundle.main.bundlePath.hasSuffix(".app"), let resources = Bundle.main.resourceURL else { return nil }
    let host = resources.appendingPathComponent("host")
    return FileManager.default.fileExists(atPath: host.appendingPathComponent("splitframe_host.py").path) ? host : nil
}

@MainActor
final class App: NSObject, NSApplicationDelegate, NSMenuDelegate, UNUserNotificationCenterDelegate {
    private let hostFolder: URL
    private let process = Process()
    private let toHost = Pipe(), fromHost = Pipe(), errors = Pipe()
    private var unread = Data()
    private var lastErrors = Data()
    private var alertText: String?
    private var quitting = false
    private var icon: NSStatusItem?
    private let state = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    private let signIn = NSMenuItem(title: "Start at Sign-in", action: #selector(toggleSignIn), keyEquivalent: "")

    init(hostFolder: URL) {
        self.hostFolder = hostFolder
    }

    // MARK: starting

    func applicationDidFinishLaunching(_ notification: Notification) {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let atSignIn = event?.eventID == AEEventID(kAEOpenApplication)
            && event?.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))?.enumCodeValue
                == OSType(keyAELaunchedAsLogInItem)
        // From the disk image or Downloads, macOS runs a copy in a temporary place, and permissions wouldn't last.
        let path = Bundle.main.bundlePath
        if path.hasPrefix("/Volumes/") || path.contains("/AppTranslocation/") {
            show("Move Splitframe to Applications first",
                 "Drag Splitframe into your Applications folder, and open it from there.")
            exit(0)
        }
        addIcon()
        if !UserDefaults.standard.bool(forKey: "welcomed") {
            welcome()
            UserDefaults.standard.set(true, forKey: "welcomed")
        }
        let notifications = UNUserNotificationCenter.current()
        notifications.delegate = self
        notifications.requestAuthorization(options: [.alert]) { _, _ in }
        startHost(showPage: !atSignIn)
    }

    private func addIcon() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = App.picture()
        item.button?.toolTip = "Splitframe"
        let menu = NSMenu()
        menu.delegate = self
        state.isEnabled = false
        menu.autoenablesItems = false
        menu.addItem(state)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Show QR Code and Status", action: #selector(showPage), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Options…", action: #selector(openOptions), keyEquivalent: ""))
        menu.addItem(NSMenuItem(title: "Open Log", action: #selector(openLog), keyEquivalent: ""))
        menu.addItem(signIn)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit Splitframe", action: #selector(quitApp), keyEquivalent: ""))
        for entry in menu.items { entry.target = self }
        item.menu = menu
        icon = item
    }

    /// A monitor with a tablet in front, in the menu bar's own color.
    private static func picture() -> NSImage {
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
            NSColor.black.set()
            let monitor = NSBezierPath(roundedRect: NSRect(x: 1.75, y: 5.75, width: 13.5, height: 9.5), xRadius: 1.5,
                                       yRadius: 1.5)
            monitor.lineWidth = 1.5
            monitor.stroke()
            NSBezierPath(rect: NSRect(x: 4.5, y: 2.5, width: 5, height: 1.5)).fill()
            let tablet = NSRect(x: 11, y: 2, width: 6, height: 9)
            NSGraphicsContext.current?.compositingOperation = .clear
            NSBezierPath(rect: tablet.insetBy(dx: -1, dy: -1)).fill()
            NSGraphicsContext.current?.compositingOperation = .sourceOver
            NSBezierPath(roundedRect: tablet, xRadius: 1, yRadius: 1).fill()
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = "Splitframe"
        return image
    }

    private func welcome() {
        let alert = NSAlert()
        alert.messageText = "Splitframe runs in the menu bar"
        alert.informativeText = """
            Its icon is at the top of the screen. The status page, which opens next, shows how to get the app on \
            your tablet.

            macOS will ask for these permissions. Allow them for Splitframe:
            • Screen Recording: to show the extra monitor, and play the sound, on the tablet.
            • Accessibility: so that touch and typing on the tablet work here.
            • Local network: so that the tablet finds this Mac over Wi-Fi.
            """
        let start = NSButton(checkboxWithTitle: "Start Splitframe when I sign in", target: nil, action: nil)
        start.state = .on
        start.sizeToFit()
        alert.accessoryView = start
        alert.addButton(withTitle: "Continue")
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
        if start.state == .on { try? SMAppService.mainApp.register() }
    }

    // MARK: the host

    private func startHost(showPage: Bool) {
        process.executableURL = hostFolder.deletingLastPathComponent().appendingPathComponent("python/bin/python3")
        // -B: nothing may be written inside the app, or its signature breaks.
        process.arguments = ["-E", "-s", "-B", hostFolder.appendingPathComponent("splitframe_host.py").path, "--tray"]
            + (showPage ? ["--show"] : [])
        process.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        process.environment = ProcessInfo.processInfo.environment.merging(["SPLITFRAME_APP": "1"]) { $1 }
        (process.standardInput, process.standardOutput, process.standardError) = (toHost, fromHost, errors)
        fromHost.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { MainActor.assumeIsolated { self.received(data) } }
        }
        errors.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { MainActor.assumeIsolated { self.lastErrors = (self.lastErrors + data).suffix(1500) } }
        }
        process.terminationHandler = { _ in
            // A moment later: what it said last may still be on its way.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { MainActor.assumeIsolated { self.hostEnded() } }
        }
        do {
            try process.run()
        } catch {
            show("Splitframe couldn't start", error.localizedDescription)
            exit(1)
        }
    }

    private func received(_ data: Data) {
        unread += data
        while let end = unread.firstIndex(of: 10) {
            let line = unread[unread.startIndex..<end]
            unread = Data(unread[(end + 1)...])
            guard let message = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else { continue }
            if let tip = message["tip"] as? String {
                icon?.button?.toolTip = tip
                let words = tip.replacingOccurrences(of: "Splitframe: ", with: "")
                state.title = words.prefix(1).uppercased() + words.dropFirst()
            } else if let words = message["notify"] as? [String], words.count == 2 {
                let content = UNMutableNotificationContent()
                (content.title, content.body) = (words[0], words[1])
                UNUserNotificationCenter.current().add(
                    UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
            } else if let target = message["open"] as? String {
                NSWorkspace.shared.open(target.hasPrefix("http://") ? URL(string: target)! : URL(fileURLWithPath: target))
            } else if let text = message["alert"] as? String {
                alertText = text
            }
        }
    }

    private func tell(_ word: String) {
        try? toHost.fileHandleForWriting.write(contentsOf: Data((word + "\n").utf8))
    }

    private func hostEnded() {
        if quitting {
            NSApp.reply(toApplicationShouldTerminate: true)
            return
        }
        if process.terminationStatus != 0 || process.terminationReason == .uncaughtSignal {
            show("Splitframe stopped", alertText ?? String(decoding: lastErrors, as: UTF8.self))
        }
        exit(process.terminationStatus)
    }

    private func show(_ title: String, _ text: String) {
        let alert = NSAlert()
        (alert.messageText, alert.informativeText) = (title, text)
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    // MARK: the menu

    @objc private func showPage() { tell("show") }
    @objc private func openOptions() { tell("options") }
    @objc private func openLog() { tell("log") }
    @objc private func quitApp() { NSApp.terminate(nil) }

    func menuNeedsUpdate(_ menu: NSMenu) {
        signIn.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }

    @objc private func toggleSignIn() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
                if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
            }
        } catch {
            show("macOS didn't change this", error.localizedDescription)
        }
    }

    // MARK: the rest of the system

    /// Opened again while it's running.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        tell("show")
        return false
    }

    /// Lets the host say goodbye to the tablet and remove the virtual monitor.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard process.isRunning else { return .terminateNow }
        quitting = true
        try? toHost.fileHandleForWriting.close()
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [process] in
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
        }
        return .terminateLater
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse) async {
        await MainActor.run { tell("show") }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions { [.banner, .list] }
}
