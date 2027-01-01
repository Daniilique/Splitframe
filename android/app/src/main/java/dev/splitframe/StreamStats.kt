package dev.splitframe

import java.util.concurrent.ConcurrentHashMap
import kotlin.math.abs

/**
 * Collects stream statistics for the overlay. Thread-safe: fed by the network and decoder threads,
 * read once a second by the UI.
 *
 * Latency without synchronized clocks: the tablet pings the host; from each pong we get the round
 * trip time and an estimate of (host clock - tablet clock), taking the sample with the smallest round
 * trip as the most accurate. The host stamps each frame with when it finished encoding, so:
 *   network = arrival on tablet - host stamp   (waiting on the PC + transfer)
 *   decode  = shown on screen  - arrival
 */
class StreamStats {
    private data class Ping(val rttMs: Long, val offsetMs: Double)

    private val pings = ArrayDeque<Ping>()
    @Volatile private var offsetMs: Double? = null
    @Volatile private var lastRttMs: Long? = null
    @Volatile private var videoWidth = 0
    @Volatile private var videoHeight = 0

    /** Host stamp for each queued frame, keyed by its presentation time (= arrival time, µs). */
    private val hostStamps = ConcurrentHashMap<Long, Long>()

    // Current one-second window.
    private var windowStart = nowNs()
    private var frames = 0
    private var videoBytes = 0L
    private var networkSum = 0.0
    private var decodeSum = 0.0
    private var networkCount = 0
    private var decodeCount = 0
    private var latencyMax = 0.0
    private var skipped = 0
    private var lagFloorMs = Double.MAX_VALUE // the lowest network lag seen: what "on time" is here
    @Volatile private var targetBitrate = 0L
    @Volatile private var targetFps = 0 // set by the PC's automatic frame rate; 0 = not told

    // Whether the decoder keeps up (StreamClient): time spent waiting for a free decoder input buffer, and
    // frames it put out, since the last check.
    private var decoderWaitNs = 0L
    private var decodedFrames = 0
    private var decoderWindowStart = nowNs() // set by the PC's automatic quality; 0 = not told

    // For lag reports to the PC (StreamClient), separate from the overlay's window.
    private var reportLagSum = 0.0
    private var reportLagCount = 0

    /** New connection: the host clock may be different. */
    @Synchronized
    fun reset() {
        pings.clear()
        offsetMs = null
        lastRttMs = null
        hostStamps.clear()
        windowStart = nowNs()
        frames = 0; videoBytes = 0; networkSum = 0.0; decodeSum = 0.0
        networkCount = 0; decodeCount = 0; latencyMax = 0.0; skipped = 0
        targetBitrate = 0; reportLagSum = 0.0; reportLagCount = 0; lagFloorMs = Double.MAX_VALUE
        targetFps = 0; decoderWaitNs = 0; decodedFrames = 0; decoderWindowStart = nowNs()
    }

    /** The frame rate the PC's automatic frame rate picked. */
    fun onTargetFps(fps: Int) {
        targetFps = fps
    }

    /** The next frame waited [ns] for the decoder to take it: all its input buffers were full. */
    @Synchronized
    fun onDecoderWait(ns: Long) {
        decoderWaitNs += ns
    }

    /**
     * Since the last call: the share of the time frames waited for the decoder (near 0 while it keeps
     * up), and how many frames a second it decoded. Starts a new window.
     */
    @Synchronized
    fun takeDecoderWindow(): Pair<Double, Double> {
        val now = nowNs()
        val seconds = (now - decoderWindowStart) / 1e9
        val result = if (seconds > 0) Pair(decoderWaitNs / 1e9 / seconds, decodedFrames / seconds) else Pair(0.0, 0.0)
        decoderWaitNs = 0; decodedFrames = 0; decoderWindowStart = now
        return result
    }

    /** How much later than usual a frame arrived (ms), or null while the clocks aren't synced yet. */
    @Synchronized
    fun behindMs(arrivalUs: Long, hostStampMs: Long): Double? {
        val offset = offsetMs ?: return null
        val network = arrivalUs / 1000.0 + offset - hostStampMs
        lagFloorMs = minOf(lagFloorMs, network)
        return network - lagFloorMs
    }

    /** A frame dropped unseen, to catch up. */
    @Synchronized
    fun onFrameDropped() {
        skipped++
    }

    /** The bitrate the PC's automatic quality picked. */
    fun onTargetBitrate(bitsPerSecond: Long) {
        targetBitrate = bitsPerSecond
    }

    /** Average network lag (ms, host stamp to arrival) since the last call; null if none was measured. */
    @Synchronized
    fun takeLagMs(): Int? {
        if (reportLagCount == 0) return null
        val lag = reportLagSum / reportLagCount
        reportLagSum = 0.0; reportLagCount = 0
        // The clocks' difference is a guess until a ping was quick. A wrong one would mislead the PC.
        if (pings.size < MAX_PINGS && pings.none { it.rttMs <= QUICK_PING_MS }) return null
        return lag.toInt()
    }

    /** 32-bit client time sent in pings. */
    fun pingTime(): Int = nowMs().toInt()

    @Synchronized
    fun onPong(echoedClientMs: Int, hostMs: Long) {
        val now = nowMs()
        val rtt = (now.toInt() - echoedClientMs).toLong() // wraps correctly in 32-bit
        if (rtt < 0 || rtt > 10_000) return
        val sent = now - rtt
        pings.addLast(Ping(rtt, hostMs - (sent + now) / 2.0))
        while (pings.size > MAX_PINGS) pings.removeFirst()
        val offset = pings.minByOrNull { it.rttMs }!!.offsetMs
        val before = offsetMs
        // A better guess: lags measured with the old one don't compare.
        if (before != null && abs(offset - before) > 20) lagFloorMs = Double.MAX_VALUE
        offsetMs = offset
        lastRttMs = rtt
    }

    @Synchronized
    fun onVideoBytes(n: Int) {
        videoBytes += n
    }

    fun onFrameQueued(ptsUs: Long, hostStampMs: Long?) {
        if (hostStampMs != null) {
            if (hostStamps.size > 500) hostStamps.clear() // frames the decoder dropped
            hostStamps[ptsUs] = hostStampMs
        }
    }

    fun onVideoSize(w: Int, h: Int) {
        videoWidth = w; videoHeight = h
    }

    fun onFrameRendered(ptsUs: Long) {
        val nowUs = nowNs() / 1000
        val decode = (nowUs - ptsUs) / 1000.0
        val stamp = hostStamps.remove(ptsUs)
        val offset = offsetMs
        synchronized(this) {
            frames++
            decodedFrames++
            decodeSum += decode; decodeCount++
            if (stamp != null && offset != null) {
                val network = ptsUs / 1000.0 + offset - stamp
                networkSum += network; networkCount++
                reportLagSum += network; reportLagCount++
                latencyMax = maxOf(latencyMax, network + decode)
            }
        }
    }

    /** A decoded frame not shown because a newer one was ready at the same time. */
    fun onFrameSkipped(ptsUs: Long) {
        hostStamps.remove(ptsUs)
        synchronized(this) { skipped++; decodedFrames++ }
    }

    /** Overlay text for the window since the last call; starts a new window. */
    @Synchronized
    fun snapshot(): String {
        val now = nowNs()
        val seconds = (now - windowStart) / 1e9
        val fps = if (seconds > 0) frames / seconds else 0.0
        val mbps = if (seconds > 0) videoBytes * 8 / seconds / 1e6 else 0.0
        val decode = if (decodeCount > 0) decodeSum / decodeCount else null
        val network = if (networkCount > 0) networkSum / networkCount else null
        val sb = StringBuilder()
        sb.append("%.0f fps   %.1f Mbit/s".format(fps, mbps))
        if (videoWidth > 0) sb.append("   ${videoWidth}×$videoHeight")
        sb.append('\n')
        if (network != null && decode != null) {
            sb.append("latency %.0f ms  (network %.0f · decode %.0f)   max %.0f".format(
                network + decode, network, decode, latencyMax))
        } else if (decode != null) {
            sb.append("decode %.0f ms   latency: syncing clocks…".format(decode))
        } else {
            sb.append("latency —")
        }
        sb.append('\n')
        sb.append("ping ${lastRttMs?.let { "$it ms" } ?: "—"}")
        if (skipped > 0) sb.append("   caught up: skipped $skipped")
        if (targetBitrate > 0) sb.append("   auto quality %.1f Mbit/s".format(targetBitrate / 1e6))
        if (targetFps > 0) sb.append("   auto %d fps".format(targetFps))

        windowStart = now
        frames = 0; videoBytes = 0; networkSum = 0.0; decodeSum = 0.0
        networkCount = 0; decodeCount = 0; latencyMax = 0.0; skipped = 0
        return sb.toString()
    }

    private fun nowNs() = System.nanoTime()
    private fun nowMs() = System.nanoTime() / 1_000_000

    private companion object {
        const val MAX_PINGS = 10
        const val QUICK_PING_MS = 100
    }
}
