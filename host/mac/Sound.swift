// The Mac's sound, for the tablet: everything it plays, as plain 32-bit float samples, left and right in turn.

import CoreMedia
import Foundation
import ScreenCaptureKit

let soundRate = 48000

func captureSound(_ configuration: SCStreamConfiguration) {
    configuration.capturesAudio = true
    configuration.sampleRate = soundRate
    configuration.channelCount = 2
}

/// Writes the sound to a pipe of the host, without ever waiting for it: the picture comes from the same capture.
final class SoundWriter: NSObject, SCStreamOutput {
    let queue = DispatchQueue(label: "sound", qos: .userInteractive)
    private let pipe: Int32
    private var waiting: [UInt8] = []  // what the pipe had no room for yet
    private var complained = false
    private static let frame = 2 * MemoryLayout<Float>.size
    private static let mostWaiting = soundRate / 2 * frame  // half a second; the host then missed the older sound

    init(pipe: Int32) {
        self.pipe = pipe
        _ = fcntl(pipe, F_SETFL, O_NONBLOCK)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio else { return }
        guard let format = sample.formatDescription?.audioStreamBasicDescription,
              format.mFormatFlags & kAudioFormatFlagIsFloat != 0, format.mBitsPerChannel == 32,
              Int(format.mSampleRate) == soundRate else {
            if !complained { note("macOS gave the sound in a format this doesn't know; streaming without it") }
            complained = true
            return
        }
        try? sample.withAudioBufferList { buffers, _ in add(buffers) }
        send()
    }

    /// macOS gives each channel in its own buffer; one buffer with both in turn is allowed too.
    private func add(_ buffers: UnsafeMutableAudioBufferListPointer) {
        guard let first = buffers.first, first.mNumberChannels > 0 else { return }
        let last = buffers[buffers.count - 1]
        let left = UnsafeBufferPointer<Float>(first), right = UnsafeBufferPointer<Float>(last)
        let step = Int(first.mNumberChannels)
        let rightOffset = buffers.count == 1 && step > 1 ? 1 : 0
        let count = min(left.count, right.count) / step
        let samples = [Float](unsafeUninitializedCapacity: count * 2) { out, used in
            for i in 0..<count {
                out[2 * i] = left[i * step]
                out[2 * i + 1] = right[i * step + rightOffset]
            }
            used = count * 2
        }
        samples.withUnsafeBytes { waiting.append(contentsOf: $0) }
    }

    private func send() {
        let sent = waiting.withUnsafeBytes { write(pipe, $0.baseAddress, $0.count) }
        if sent > 0 { waiting.removeFirst(sent) }
        let tooMuch = waiting.count - SoundWriter.mostWaiting
        if tooMuch > 0 {  // whole frames, or left and right would swap
            waiting.removeFirst((tooMuch + SoundWriter.frame - 1) / SoundWriter.frame * SoundWriter.frame)
        }
    }
}
