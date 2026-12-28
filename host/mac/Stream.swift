// splitframe-mac stream: adds a virtual monitor and writes each new picture of it to stdout, as plain NV12 at
// exactly --width x --height. For splitframe_mac.py. It runs until stdin closes; then the monitor is gone too.
// With --input, stdin brings the tablet's touches and keys (see Input.swift); --sound-to is for Sound.swift.

import CoreMedia
import CoreVideo
import Foundation
import ScreenCaptureKit

final class PictureWriter: NSObject, SCStreamOutput, SCStreamDelegate {
    let queue = DispatchQueue(label: "pictures", qos: .userInteractive)
    private let width: Int, height: Int
    private var picture: [UInt8]

    init(width: Int, height: Int) {
        self.width = width
        self.height = height
        picture = [UInt8](repeating: 0, count: width * height * 3 / 2)
    }

    /// While this waits for the reader, macOS skips pictures instead of letting them pile up.
    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, let buffer = newPicture(sample) else { return }
        guard CVPixelBufferGetWidth(buffer) == width, CVPixelBufferGetHeight(buffer) == height else {
            quit("the picture has the wrong size", 1)
        }
        copyRows(of: buffer)
        picture.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                let n = write(STDOUT_FILENO, bytes.baseAddress! + sent, bytes.count - sent)
                if n < 0 && errno == EINTR { continue }
                if n <= 0 { exit(0) }  // the host is gone
                sent += n
            }
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        quit("macOS stopped the screen capture (\(error.localizedDescription))", 1)
    }

    /// The brightness rows, then the color rows, without the padding a row can have in memory.
    private func copyRows(of buffer: CVPixelBuffer) {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        picture.withUnsafeMutableBytes { to in
            var offset = 0
            for (plane, rows) in [(0, height), (1, height / 2)] {
                guard let from = CVPixelBufferGetBaseAddressOfPlane(buffer, plane) else { return }
                let stride = CVPixelBufferGetBytesPerRowOfPlane(buffer, plane)
                for row in 0..<rows {
                    memcpy(to.baseAddress! + offset, from + row * stride, width)
                    offset += width
                }
            }
        }
    }
}

/// Set before `ready` is signalled in startStream, and only read after.
private var streamedDisplay: CGDirectDisplayID?

/// Holds what must stay alive while streaming.
struct Streaming {
    let monitor: CGVirtualDisplay
    let writer: PictureWriter
    let sound: SoundWriter?
    let stream: SCStream
    let activity: NSObjectProtocol
}

func startStream(_ options: Options) async throws -> Streaming {
    signal(SIGPIPE, SIG_IGN)
    let ready = DispatchSemaphore(value: 0)  // until the monitor is there
    var input: Input?
    Thread.detachNewThread {
        while let line = readLine() {
            if input == nil && ready.wait(timeout: .now()) == .success, let id = streamedDisplay {
                input = Input(displayID: id)
            }
            input?.handle(line)
        }
        input?.releaseAll()  // the host closed it, or is gone
        exit(0)
    }
    try checkCapturePermission()
    let monitor = try addMonitor(options)
    guard try await wait(seconds: 12, until: { onlineDisplays().contains(monitor.displayID) }) else {
        throw Failure(message: "macOS accepted the virtual monitor, but it never appeared")
    }
    try await setSize(monitor.displayID, options)
    note("virtual monitor: \(describe(CGDisplayCopyDisplayMode(monitor.displayID)))")
    if options.input {
        streamedDisplay = monitor.displayID
        ready.signal()
    }
    // So that macOS doesn't slow this program down: it has no window.
    let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical],
                                                         reason: "Streaming to a tablet")
    let (filter, configuration) = try await captureSetup(monitor.displayID, options)
    let writer = PictureWriter(width: options.width, height: options.height)
    let sound = options.soundTo.map { SoundWriter(pipe: Int32($0)) }
    if sound != nil { captureSound(configuration) }
    let stream = SCStream(filter: filter, configuration: configuration, delegate: writer)
    try stream.addStreamOutput(writer, type: .screen, sampleHandlerQueue: writer.queue)
    if let sound = sound { try stream.addStreamOutput(sound, type: .audio, sampleHandlerQueue: sound.queue) }
    try await stream.startCapture()
    return Streaming(monitor: monitor, writer: writer, sound: sound, stream: stream, activity: activity)
}
