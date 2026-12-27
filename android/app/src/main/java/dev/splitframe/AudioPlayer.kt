package dev.splitframe

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import org.json.JSONObject
import java.nio.ByteBuffer
import java.util.concurrent.LinkedBlockingDeque
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * Plays the PC's audio (raw PCM from the host) with low latency.
 *
 * Network data goes into a queue that a playback thread drains into an AudioTrack. If the queue
 * grows past [MAX_QUEUE_MS] (Wi-Fi hiccup, clock drift), the oldest audio is dropped so sound
 * stays in sync with the picture instead of lagging further and further behind.
 */
class AudioPlayer {
    private val queue = LinkedBlockingDeque<ByteArray>()
    private val queuedBytes = AtomicInteger(0)
    @Volatile private var track: AudioTrack? = null
    @Volatile private var bytesPerSecond = 0
    @Volatile private var running = true
    private val thread = Thread(::playLoop, "audio-player").apply { start() }

    /** Format packet from the host: {"rate", "channels", "format": "f32" | "s16"}. */
    fun configure(json: String) {
        val cfg = JSONObject(json)
        val rate = cfg.getInt("rate")
        val channels = cfg.getInt("channels")
        val float = cfg.optString("format") == "f32"
        val encoding = if (float) AudioFormat.ENCODING_PCM_FLOAT else AudioFormat.ENCODING_PCM_16BIT
        val mask = if (channels == 1) AudioFormat.CHANNEL_OUT_MONO else AudioFormat.CHANNEL_OUT_STEREO
        val minBuf = AudioTrack.getMinBufferSize(rate, mask, encoding)
        val bps = rate * channels * (if (float) 4 else 2)

        synchronized(this) {
            releaseTrack()
            queue.clear(); queuedBytes.set(0)
            bytesPerSecond = bps
            track = AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                    .build())
                .setAudioFormat(AudioFormat.Builder()
                    .setSampleRate(rate)
                    .setEncoding(encoding)
                    .setChannelMask(mask)
                    .build())
                .setBufferSizeInBytes(maxOf(minBuf * 2, bps * 40 / 1000))
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                .build()
                .also { it.play() }
        }
    }

    /** Audio data packet. [data] must not be reused by the caller. */
    fun enqueue(data: ByteArray) {
        if (track == null) return
        queue.offer(data)
        queuedBytes.addAndGet(data.size)
        // Too far behind: drop the oldest audio, keeping ~TARGET_QUEUE_MS.
        val bps = bytesPerSecond
        if (bps > 0 && queuedBytes.get() > bps * MAX_QUEUE_MS / 1000) {
            while (queuedBytes.get() > bps * TARGET_QUEUE_MS / 1000) {
                val dropped = queue.pollFirst() ?: break
                queuedBytes.addAndGet(-dropped.size)
            }
        }
    }

    fun release() {
        running = false
        thread.interrupt()
        // StreamClient.stop() can interrupt the caller here. It mustn't see an exception: it would skip the rest of
        // its cleanup, and the decoder would stay on the screen, so no later connection could show a picture.
        var interrupted = false
        try {
            thread.join(500)
        } catch (_: InterruptedException) {
            interrupted = true
        }
        synchronized(this) { releaseTrack() }
        if (interrupted) Thread.currentThread().interrupt()
    }

    private fun playLoop() {
        try {
            while (running) {
                val chunk = queue.poll(100, TimeUnit.MILLISECONDS) ?: continue
                queuedBytes.addAndGet(-chunk.size)
                val t = track ?: continue
                try {
                    t.write(ByteBuffer.wrap(chunk), chunk.size, AudioTrack.WRITE_BLOCKING)
                } catch (_: IllegalStateException) {
                    // Track replaced or released by configure()/release(); skip this chunk.
                }
            }
        } catch (_: InterruptedException) {
        }
    }

    private fun releaseTrack() {
        track?.let {
            try { it.pause(); it.flush() } catch (_: IllegalStateException) {}
            it.release()
        }
        track = null
    }

    companion object {
        private const val MAX_QUEUE_MS = 150
        private const val TARGET_QUEUE_MS = 40
    }
}
