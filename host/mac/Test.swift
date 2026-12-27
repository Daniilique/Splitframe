// splitframe-mac test: can this Mac add a virtual monitor, and can its picture and sound be captured?
// It adds a monitor, shows a moving bar on it, captures it for a few seconds, prints what it got and removes
// the monitor again. It saves nothing and sends nothing.

import AppKit
import CoreMedia
import CoreVideo
import ScreenCaptureKit

func say(_ text: String) {
    print(text)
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

/// splitframe-mac move: the moving bar on the monitor that `stream` added, for host/tests/screen_stream.py.
@MainActor
func runMove(_ options: Options) async throws {
    func monitor() -> CGDirectDisplayID? {
        onlineDisplays().first { CGDisplayVendorNumber($0) == vendorID && CGDisplayModelNumber($0) == productID }
    }
    guard try await wait(seconds: 20, until: { monitor() != nil }), let id = monitor() else {
        throw Failure(message: "Splitframe's monitor didn't appear")
    }
    let window = try await showMovingBar(on: id)
    try await Task.sleep(nanoseconds: UInt64(options.seconds) * 1_000_000_000)
    window.close()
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
        guard type == .screen, let picture = newPicture(sample) else { return }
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
    let (filter, configuration) = try await captureSetup(displayID, options)
    configuration.capturesAudio = true
    configuration.sampleRate = 48000
    configuration.channelCount = 2

    let counter = Counter()
    let stream = SCStream(filter: filter, configuration: configuration, delegate: counter)
    try stream.addStreamOutput(counter, type: .screen, sampleHandlerQueue: counter.queue)
    try stream.addStreamOutput(counter, type: .audio, sampleHandlerQueue: counter.queue)
    try await stream.startCapture()
    try await Task.sleep(nanoseconds: UInt64(options.seconds) * 1_000_000_000)
    try? await stream.stopCapture()  // (fails if it already stopped by itself; the counter has the reason)
    return counter
}

// MARK: - The test

@MainActor
func runTest(_ options: Options) async throws {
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
    try checkCapturePermission()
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
