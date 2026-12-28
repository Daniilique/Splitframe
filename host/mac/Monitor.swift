// The virtual monitor, and what its capture needs. Used by both the test and the stream.

import CoreGraphics
import CoreMedia
import CoreVideo
import ScreenCaptureKit

let vendorID: UInt32 = 0x5350, productID: UInt32 = 0x4652  // made up: "SP", "FR"

func onlineDisplays() -> [CGDirectDisplayID] {
    var ids = [CGDirectDisplayID](repeating: 0, count: 32)
    var count: UInt32 = 0
    guard CGGetOnlineDisplayList(UInt32(ids.count), &ids, &count) == .success else { return [] }
    return Array(ids.prefix(Int(count)))
}

func checkVirtualMonitors() throws {
    for name in ["CGVirtualDisplay", "CGVirtualDisplayDescriptor", "CGVirtualDisplaySettings", "CGVirtualDisplayMode"]
    where NSClassFromString(name) == nil {
        throw Failure(message: "This macOS version has no \(name), so it can't add a virtual monitor this way.")
    }
}

/// The monitor stays for as long as the returned object does.
func addMonitor(_ options: Options) throws -> CGVirtualDisplay {
    try checkVirtualMonitors()
    let descriptor = CGVirtualDisplayDescriptor()
    descriptor.queue = DispatchQueue.main
    descriptor.name = "Splitframe"
    descriptor.maxPixelsWide = UInt32(options.width)
    descriptor.maxPixelsHigh = UInt32(options.height)
    let millimetersPerPixel = 25.4 / 250  // about a tablet's density
    descriptor.sizeInMillimeters = CGSize(width: Double(options.width) * millimetersPerPixel,
                                          height: Double(options.height) * millimetersPerPixel)
    descriptor.vendorID = vendorID
    descriptor.productID = productID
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
    note("It started at \(describe(CGDisplayCopyDisplayMode(id))); switching.")
    let all = [kCGDisplayShowDuplicateLowResolutionModes: kCFBooleanTrue] as CFDictionary
    let modes = CGDisplayCopyAllDisplayModes(id, all) as? [CGDisplayMode] ?? []
    var problem = "that resolution isn't in its list"
    if let wanted = modes.filter({ fits($0) }).max(by: { $0.refreshRate < $1.refreshRate }) {
        let error = CGDisplaySetDisplayMode(id, wanted, nil)  // (until this program ends)
        if error == .success, try await wait(seconds: 3, until: { fits(CGDisplayCopyDisplayMode(id)) }) { return }
        problem = "switching didn't work (error \(error.rawValue))"
    }
    throw Failure(message: "The virtual monitor isn't \(options.width)x\(options.height): \(problem). It has: "
                  + modes.map { describe($0) }.joined(separator: ", "))
}

/// `code` is what the program exits with.
struct Failure: Error {
    let message: String
    var code: Int32 = 1
}

func checkCapturePermission() throws {
    guard CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() else {
        throw Failure(message: """
            screen recording isn't allowed yet. Open System Settings > Privacy & Security > Screen Recording \
            (its name varies by macOS version), turn on the program you ran this from (usually Terminal), quit \
            and reopen it, and try again
            """, code: 3)
    }
}

/// Everything on the monitor `displayID`, at the size and rate in `options`.
func captureSetup(_ displayID: CGDirectDisplayID, _ options: Options) async throws
    -> (filter: SCContentFilter, configuration: SCStreamConfiguration) {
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
    configuration.colorMatrix = CGDisplayStream.yCbCrMatrix_ITU_R_709_2
    configuration.showsCursor = options.showMouse
    return (SCContentFilter(display: display, excludingWindows: []), configuration)
}

/// The picture in `sample`, if it's a new one. (When nothing changed, macOS sends samples without one.)
func newPicture(_ sample: CMSampleBuffer) -> CVPixelBuffer? {
    guard let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                      as? [[SCStreamFrameInfo: Any]])?.first,
          let status = info[.status] as? Int, status == SCFrameStatus.complete.rawValue else { return nil }
    return CMSampleBufferGetImageBuffer(sample)
}
