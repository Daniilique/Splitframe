// A test for Mac support: can this Mac add a virtual monitor, and can its picture and sound be captured?
// It adds a monitor, shows a moving bar on it, captures it for a few seconds, prints what it got and removes
// the monitor again. It saves nothing and sends nothing. See README.md in this folder.

import AppKit
import CoreMedia
import CoreVideo
import ScreenCaptureKit

struct Failure: Error {
    let message: String
    var code: Int32 = 1
}

func say(_ text: String) {
    print(text)
    fflush(stdout)
}

// MARK: - Options

struct Options {
    var width = 2560, height = 1600, fps = 60, seconds = 10
    var hiDPI = false

    static let usage = """
        Usage: splitframe-mac-test [--width 2560] [--height 1600] [--fps 60] [--seconds 10] [--hidpi]
          --hidpi  a sharp (Retina) monitor: the same pixels, with text and windows twice as large
        """

    init(_ arguments: [String]) throws {
        var rest = arguments[...]
        func number(_ name: String, _ range: ClosedRange<Int>) throws -> Int {
            guard let text = rest.popFirst(), let value = Int(text), range.contains(value) else {
                throw Failure(message: "\(name) needs a number from \(range.lowerBound) to \(range.upperBound).", code: 2)
            }
            return value
        }
        while let argument = rest.popFirst() {
            switch argument {
            case "--width": width = try number(argument, 640...7680) & ~1
            case "--height": height = try number(argument, 480...7680) & ~1
            case "--fps": fps = try number(argument, 10...120)
            case "--seconds": seconds = try number(argument, 2...600)
            case "--hidpi": hiDPI = true
            case "-h", "--help": throw Failure(message: Options.usage, code: 0)
            default: throw Failure(message: "Unknown option: \(argument)\n\(Options.usage)", code: 2)
            }
        }
    }
}

// MARK: - The virtual monitor

func onlineDisplays() -> [CGDirectDisplayID] {
    var ids = [CGDirectDisplayID](repeating: 0, count: 32)
    var count: UInt32 = 0
    guard CGGetOnlineDisplayList(UInt32(ids.count), &ids, &count) == .success else { return [] }
    return Array(ids.prefix(Int(count)))
}

/// The monitor stays for as long as the returned object does.
func addMonitor(_ options: Options) throws -> CGVirtualDisplay {
    for name in ["CGVirtualDisplay", "CGVirtualDisplayDescriptor", "CGVirtualDisplaySettings", "CGVirtualDisplayMode"]
    where NSClassFromString(name) == nil {
        throw Failure(message: "This macOS version has no \(name), so it can't add a virtual monitor this way.")
    }
    let descriptor = CGVirtualDisplayDescriptor()
    descriptor.queue = DispatchQueue.main
    descriptor.name = "Splitframe"
    descriptor.maxPixelsWide = UInt32(options.width)
    descriptor.maxPixelsHigh = UInt32(options.height)
    let millimetersPerPixel = 25.4 / 250  // about a tablet's density
    descriptor.sizeInMillimeters = CGSize(width: Double(options.width) * millimetersPerPixel,
                                          height: Double(options.height) * millimetersPerPixel)
    descriptor.vendorID = 0x5350
    descriptor.productID = 0x4652
    descriptor.serialNum = 1
    // sRGB
    descriptor.redPrimary = CGPoint(x: 0.640, y: 0.330)
    descriptor.greenPrimary = CGPoint(x: 0.300, y: 0.600)
    descriptor.bluePrimary = CGPoint(x: 0.150, y: 0.060)
    descriptor.whitePoint = CGPoint(x: 0.3127, y: 0.3290)
    guard let display = CGVirtualDisplay(descriptor: descriptor) else {
        throw Failure(message: "macOS refused to add a virtual monitor.")
    }
    let settings = CGVirtualDisplaySettings()
    settings.hiDPI = options.hiDPI ? 1 : 0
    let scale = options.hiDPI ? 2 : 1  // a Retina mode is given in points
    settings.modes = [CGVirtualDisplayMode(width: UInt32(options.width / scale), height: UInt32(options.height / scale),
                                           refreshRate: Double(options.fps))]
    guard display.apply(settings) else {
        throw Failure(message: "macOS added the monitor but refused \(options.width)x\(options.height) at \(options.fps) Hz.")
    }
    return display
}

func wait(seconds: Double, until done: () -> Bool) async throws -> Bool {
    let deadline = Date().addingTimeInterval(seconds)
    while !done() {
        if Date() > deadline { return false }
        try await Task.sleep(nanoseconds: 50_000_000)
    }
    return true
}

func describe(_ mode: CGDisplayMode?) -> String {
    guard let mode = mode else { return "unknown" }
    return "\(mode.pixelWidth)x\(mode.pixelHeight) pixels (\(mode.width)x\(mode.height) points) "
        + "\(Int(mode.refreshRate.rounded())) Hz"
}

/// Waits for the monitor to get the size asked for. macOS can start it at another one of its resolutions
/// (seen on an Apple chip); then this switches it.
func setSize(_ id: CGDirectDisplayID, _ options: Options) async throws {
    let scale = options.hiDPI ? 2 : 1
    func fits(_ mode: CGDisplayMode?) -> Bool {
        guard let mode = mode else { return false }
        return mode.pixelWidth == options.width && mode.pixelHeight == options.height
            && mode.width == options.width / scale
    }
    // (It appears before its resolution is set, as 1x1.)
    if try await wait(seconds: 2, until: { fits(CGDisplayCopyDisplayMode(id)) }) { return }
    say("  It started at \(describe(CGDisplayCopyDisplayMode(id))); switching.")
    let all = [kCGDisplayShowDuplicateLowResolutionModes: kCFBooleanTrue] as CFDictionary
    let modes = CGDisplayCopyAllDisplayModes(id, all) as? [CGDisplayMode] ?? []
    var problem = "that resolution isn't in its list"
    if let wanted = modes.filter({ fits($0) }).max(by: { $0.refreshRate < $1.refreshRate }) {
        let error = CGDisplaySetDisplayMode(id, wanted, nil)  // (until this program ends)
        if error == .success, try await wait(seconds: 3, until: { fits(CGDisplayCopyDisplayMode(id)) }) { return }
        problem = "switching didn't work (error \(error.rawValue))"
    }
    throw Failure(message: "The virtual monitor isn't \(options.width)x\(options.height): \(problem). It has:\n"
                  + modes.map { "  " + describe($0) }.joined(separator: "\n"))
}

// MARK: - Something that moves

@MainActor
func showMovingBar(on displayID: CGDirectDisplayID) async throws -> NSWindow {
    func screen() -> NSScreen? {
        NSScreen.screens.first {
            ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == displayID
        }
    }
    guard try await wait(seconds: 5, until: { screen() != nil }), let screen = screen() else {
        throw Failure(message: "The monitor was added, but programs can't put windows on it.")
    }
    let window = NSWindow(contentRect: screen.frame, styleMask: .borderless, backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.level = .floating
    window.ignoresMouseEvents = true
    window.backgroundColor = .black
    let view = NSView(frame: NSRect(origin: .zero, size: screen.frame.size))
    view.wantsLayer = true
    window.contentView = view
    let bar = CALayer()
    bar.backgroundColor = NSColor.white.cgColor
    bar.frame = CGRect(x: 0, y: 0, width: view.bounds.width / 10, height: view.bounds.height)
    view.layer?.addSublayer(bar)
    window.setFrame(screen.frame, display: true)
    window.orderFrontRegardless()
    let move = CABasicAnimation(keyPath: "position.x")
    move.fromValue = 0
    move.toValue = view.bounds.width
    move.duration = 2
    move.autoreverses = true
    move.repeatCount = .infinity
    bar.add(move, forKey: "move")
    return window
}

// MARK: - Capture

/// Counts what arrives. Everything runs on `queue`.
final class Counter: NSObject, SCStreamOutput, SCStreamDelegate {
    let queue = DispatchQueue(label: "capture")
    private(set) var times: [Double] = []  // when each new picture arrived
    private(set) var size = (0, 0)
    private(set) var darkest = 255, brightest = 0  // of all pictures
    private(set) var soundBuffers = 0
    private(set) var problem: String?

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        if type == .audio {
            soundBuffers += 1
            return
        }
        guard type == .screen,
              let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                          as? [[SCStreamFrameInfo: Any]])?.first,
              let status = info[.status] as? Int, status == SCFrameStatus.complete.rawValue,
              let picture = CMSampleBufferGetImageBuffer(sample) else { return }  // (idle: nothing changed)
        times.append(ProcessInfo.processInfo.systemUptime)
        size = (CVPixelBufferGetWidth(picture), CVPixelBufferGetHeight(picture))
        measureBrightness(picture)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        queue.async { self.problem = error.localizedDescription }
    }

    /// A few hundred points of the brightness plane, to tell a real picture from an empty one.
    private func measureBrightness(_ picture: CVPixelBuffer) {
        CVPixelBufferLockBaseAddress(picture, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(picture, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddressOfPlane(picture, 0) else { return }
        let pixels = base.assumingMemoryBound(to: UInt8.self)
        let row = CVPixelBufferGetBytesPerRowOfPlane(picture, 0)
        for y in stride(from: 0, to: size.1, by: max(size.1 / 10, 1)) {
            for x in stride(from: 0, to: size.0, by: max(size.0 / 40, 1)) {
                let value = Int(pixels[y * row + x])
                darkest = min(darkest, value)
                brightest = max(brightest, value)
            }
        }
    }
}

func capture(_ displayID: CGDirectDisplayID, _ options: Options) async throws -> Counter {
    var found: SCDisplay?
    for _ in 0..<20 where found == nil {  // it can take a moment to be listed
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        found = content.displays.first { $0.displayID == displayID }
        if found == nil { try await Task.sleep(nanoseconds: 250_000_000) }
    }
    guard let display = found else {
        throw Failure(message: "The monitor was added, but screen capture doesn't list it.")
    }
    let configuration = SCStreamConfiguration()
    configuration.width = options.width
    configuration.height = options.height
    configuration.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange  // NV12, what the encoder takes
    configuration.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(options.fps))
    configuration.queueDepth = 4
    configuration.capturesAudio = true
    configuration.sampleRate = 48000
    configuration.channelCount = 2

    let counter = Counter()
    let stream = SCStream(filter: SCContentFilter(display: display, excludingWindows: []),
                          configuration: configuration, delegate: counter)
    try stream.addStreamOutput(counter, type: .screen, sampleHandlerQueue: counter.queue)
    try stream.addStreamOutput(counter, type: .audio, sampleHandlerQueue: counter.queue)
    try await stream.startCapture()
    try await Task.sleep(nanoseconds: UInt64(options.seconds) * 1_000_000_000)
    try? await stream.stopCapture()  // (fails if it already stopped by itself; the counter has the reason)
    return counter
}

// MARK: - The test

@MainActor
func run(_ options: Options) async throws {
    let version = ProcessInfo.processInfo.operatingSystemVersion
    #if arch(arm64)
    let chip = "Apple chip"
    #else
    let chip = "Intel chip"
    #endif
    say("macOS \(version.majorVersion).\(version.minorVersion).\(version.patchVersion), \(chip)")

    // 1. The monitor
    var monitor: CGVirtualDisplay? = try addMonitor(options)
    let id = monitor!.displayID
    guard try await wait(seconds: 5, until: { onlineDisplays().contains(id) }) else {
        throw Failure(message: "macOS accepted the virtual monitor, but it never appeared.")
    }
    try await setSize(id, options)
    let mode = CGDisplayCopyDisplayMode(id)
    say("Virtual monitor: OK, \(mode?.pixelWidth ?? 0)x\(mode?.pixelHeight ?? 0) pixels (\(mode?.width ?? 0)x\(mode?.height ?? 0) points), "
        + "\(Int((mode?.refreshRate ?? 0).rounded())) Hz")

    // 2. Its picture, and the Mac's sound
    guard CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() else {
        throw Failure(message: """
            Screen capture: not allowed yet.
            Open System Settings > Privacy & Security > Screen Recording (its name varies by macOS version),
            turn on the program you ran this from (usually Terminal), quit and reopen it, and run this again.
            """, code: 3)
    }
    let window = try await showMovingBar(on: id)
    say("Capturing for \(options.seconds) seconds...")
    let counter = try await capture(id, options)
    window.close()
    let result = counter.queue.sync {
        (times: counter.times, size: counter.size, dark: counter.darkest, bright: counter.brightest,
         sound: counter.soundBuffers, problem: counter.problem)
    }

    // 3. Removing it
    monitor = nil
    let removed = try await wait(seconds: 5, until: { !onlineDisplays().contains(id) })

    if let problem = result.problem { throw Failure(message: "Screen capture stopped: \(problem)") }
    guard let first = result.times.first, let last = result.times.last, result.times.count > 1 else {
        throw Failure(message: "Screen capture: it started, but no pictures arrived.")
    }
    let rate = Double(result.times.count - 1) / (last - first)
    let gap = zip(result.times.dropFirst(), result.times).map { $0 - $1 }.max() ?? 0
    say(String(format: "Screen capture: %dx%d, %.1f new pictures a second (asked for %d), longest gap %.0f ms",
               result.size.0, result.size.1, rate, options.fps, gap * 1000))
    say("Sound capture: " + (result.sound > 0 ? "OK, \(result.sound) pieces arrived" : "nothing arrived"))
    say("Removing the monitor: " + (removed ? "OK" : "it's still there"))
    guard result.bright - result.dark > 100 else {
        throw Failure(message: "The pictures don't show the moving bar (brightness \(result.dark) to \(result.bright)).")
    }
    say("PASSED: this Mac can add a virtual monitor and capture it.")
}

setvbuf(stdout, nil, _IOLBF, 0)
do {
    let options = try Options(Array(CommandLine.arguments.dropFirst()))
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)  // no Dock icon
    Task { @MainActor in
        do {
            try await run(options)
            exit(0)
        } catch let failure as Failure {
            say("FAILED: \(failure.message)")
            exit(failure.code)
        } catch {
            say("FAILED: \(error.localizedDescription)")
            exit(1)
        }
    }
    app.run()
} catch let failure as Failure {
    say(failure.message)
    exit(failure.code)
}
