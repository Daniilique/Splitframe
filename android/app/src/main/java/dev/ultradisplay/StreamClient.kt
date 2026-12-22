package dev.ultradisplay

import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Build
import android.view.Surface
import java.io.BufferedInputStream
import java.io.DataInputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Connects to the host, sends a one-line JSON "hello" describing this screen, then decodes the
 * H.264 stream straight onto [surface]. Reconnects automatically until [stop] is called.
 *
 * Client -> host after the hello: 5-byte input messages from [TouchMouse].
 *
 * Wire format (host -> client), repeated:
 *   u8  type    1 = codec config (SPS/PPS), 2 = video frame (one access unit),
 *               3 = audio format (JSON), 4 = audio data (PCM) -> [AudioPlayer],
 *               5 = next frame's host timestamp (u64 ms), 6 = pong (u32 echo, u64 host ms) -> [stats]
 * Client -> host also includes a ping (type 7, u32 client ms) once a second.
 *   u8  flags   bit 0 = keyframe
 *   u32 length  big-endian
 *   ... payload, Annex-B (00 00 00 01 start codes)
 */
class StreamClient(
    private val host: String,
    private val port: Int,
    private val surface: Surface,
    private val width: Int,
    private val height: Int,
    private val hello: String,
    private val listener: Listener,
) {
    interface Listener {
        /** Status text to overlay on the screen, or null to hide it (video is playing). */
        fun onStatus(text: String?)
        fun onVideoSize(width: Int, height: Int)
    }

    @Volatile private var running = false
    @Volatile private var socket: Socket? = null
    @Volatile private var inputQueue: LinkedBlockingQueue<ByteArray>? = null
    private var thread: Thread? = null

    /** Live statistics for the overlay. */
    val stats = StreamStats()

    /** Queue an input message for the host. Dropped while not connected. Safe from any thread. */
    fun sendInput(message: ByteArray) {
        inputQueue?.offer(message)
    }

    fun start() {
        running = true
        thread = Thread(::runLoop, "stream-client").also { it.start() }
    }

    fun stop() {
        running = false
        try { socket?.close() } catch (_: IOException) {}
        thread?.interrupt()
        thread?.join(2000)
        thread = null
    }

    private fun runLoop() {
        while (running) {
            listener.onStatus("Connecting to $host:$port…")
            var error: String? = null
            try {
                session()
            } catch (e: Exception) {
                error = e.message ?: e.javaClass.simpleName
            }
            if (!running) break
            listener.onStatus("Disconnected${error?.let { ": $it" } ?: ""}\nRetrying…")
            try { Thread.sleep(1000) } catch (_: InterruptedException) { break }
        }
    }

    private fun session() {
        val s = Socket()
        socket = s
        s.use { sock ->
            sock.tcpNoDelay = true
            sock.receiveBufferSize = 1 shl 20
            sock.connect(InetSocketAddress(host, port), 3000)
            if (!running) return
            listener.onStatus("Connected. Waiting for video…")
            stats.reset()

            val out = sock.getOutputStream()
            out.write((hello + "\n").toByteArray())
            out.flush()
            val input = DataInputStream(BufferedInputStream(sock.getInputStream(), 1 shl 16))

            val codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
            val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height).apply {
                setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, maxOf(width * height, 1 shl 20))
                setInteger(MediaFormat.KEY_PRIORITY, 0) // realtime
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
                }
            }
            codec.configure(format, surface, null, 0)
            codec.start()

            val active = AtomicBoolean(true)
            val output = Thread({ drainOutput(codec, active) }, "decoder-output")
            output.start()
            val queue = LinkedBlockingQueue<ByteArray>()
            val sender = Thread({ sendLoop(out, queue, active) }, "input-sender")
            sender.start()
            inputQueue = queue
            var audio: AudioPlayer? = null
            try {
                feedInput(codec, input) { type, data ->
                    if (type == TYPE_AUDIO_FORMAT) {
                        audio = (audio ?: AudioPlayer()).also { it.configure(String(data)) }
                    } else {
                        audio?.enqueue(data)
                    }
                }
            } finally {
                audio?.release()
                inputQueue = null
                active.set(false)
                output.join(1000)
                sender.join(1000)
                try { codec.stop() } catch (_: Exception) {}
                codec.release()
            }
        }
    }

    private fun feedInput(codec: MediaCodec, input: DataInputStream, onAudio: (Int, ByteArray) -> Unit) {
        var buf = ByteArray(1 shl 18)
        var nextFrameStamp: Long? = null
        while (running) {
            val type = input.readUnsignedByte()
            val flags = input.readUnsignedByte()
            val length = input.readInt()
            if (length < 0 || length > MAX_PACKET) throw IOException("Bad packet length $length")
            if (type == TYPE_FRAME_TIME || type == TYPE_PONG) {
                if (length < 8) throw IOException("Bad packet")
                if (buf.size < length) buf = ByteArray(length)
                input.readFully(buf, 0, length)
                val bb = java.nio.ByteBuffer.wrap(buf, 0, length)
                if (type == TYPE_FRAME_TIME) nextFrameStamp = bb.getLong()
                else stats.onPong(bb.getInt(), bb.getLong())
                continue
            }
            if (type == TYPE_AUDIO_FORMAT || type == TYPE_AUDIO_DATA) {
                val data = ByteArray(length) // handed to the audio thread, so not the shared buffer
                input.readFully(data)
                onAudio(type, data)
                continue
            }
            if (type != TYPE_CONFIG && type != TYPE_FRAME) { // unknown: skip, for forward compatibility
                input.skipBytes(length)
                continue
            }
            if (buf.size < length) buf = ByteArray(length)
            input.readFully(buf, 0, length)
            val arrivalUs = System.nanoTime() / 1000
            stats.onVideoBytes(length)

            var index: Int
            do {
                index = codec.dequeueInputBuffer(100_000)
                if (!running) return
            } while (index < 0)

            val ib = codec.getInputBuffer(index) ?: throw IOException("No decoder input buffer")
            ib.clear()
            if (ib.capacity() < length) throw IOException("Frame too large for decoder ($length bytes)")
            ib.put(buf, 0, length)

            var codecFlags = 0
            if (type == TYPE_CONFIG) codecFlags = codecFlags or MediaCodec.BUFFER_FLAG_CODEC_CONFIG
            if (flags and FLAG_KEYFRAME != 0) codecFlags = codecFlags or MediaCodec.BUFFER_FLAG_KEY_FRAME
            // The arrival time doubles as the presentation time, so the decoder hands it back with
            // the decoded frame and we can measure decode time.
            if (type == TYPE_FRAME) {
                stats.onFrameQueued(arrivalUs, nextFrameStamp)
                nextFrameStamp = null
            }
            codec.queueInputBuffer(index, 0, length, arrivalUs, codecFlags)
        }
    }

    private fun sendLoop(out: java.io.OutputStream, queue: LinkedBlockingQueue<ByteArray>, active: AtomicBoolean) {
        try {
            var nextPing = 0L
            while (active.get()) {
                val now = System.nanoTime()
                if (now >= nextPing) {
                    out.write(java.nio.ByteBuffer.allocate(5).put(TYPE_PING.toByte()).putInt(stats.pingTime()).array())
                    out.flush()
                    nextPing = now + PING_INTERVAL_NS
                }
                val first = queue.poll(200, TimeUnit.MILLISECONDS) ?: continue
                out.write(first)
                while (true) out.write(queue.poll() ?: break) // batch whatever else is waiting
                out.flush()
            }
        } catch (_: IOException) {
            // Socket closed; the reader side will notice and reconnect.
        } catch (_: InterruptedException) {
        }
    }

    private fun drainOutput(codec: MediaCodec, active: AtomicBoolean) {
        val info = MediaCodec.BufferInfo()
        var firstFrame = true
        try {
            while (active.get()) {
                val index = codec.dequeueOutputBuffer(info, 10_000)
                when {
                    index >= 0 -> {
                        // Render immediately: no frame pacing, lowest latency.
                        codec.releaseOutputBuffer(index, true)
                        stats.onFrameRendered(info.presentationTimeUs)
                        if (firstFrame) {
                            firstFrame = false
                            listener.onStatus(null)
                        }
                    }
                    index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        val f = codec.outputFormat
                        val w = if (f.containsKey("crop-right") && f.containsKey("crop-left"))
                            f.getInteger("crop-right") - f.getInteger("crop-left") + 1
                        else f.getInteger(MediaFormat.KEY_WIDTH)
                        val h = if (f.containsKey("crop-bottom") && f.containsKey("crop-top"))
                            f.getInteger("crop-bottom") - f.getInteger("crop-top") + 1
                        else f.getInteger(MediaFormat.KEY_HEIGHT)
                        stats.onVideoSize(w, h)
                        listener.onVideoSize(w, h)
                    }
                }
            }
        } catch (_: IllegalStateException) {
            // Codec was stopped underneath us; session is ending.
        }
    }

    companion object {
        private const val TYPE_CONFIG = 1
        private const val TYPE_FRAME = 2
        private const val TYPE_AUDIO_FORMAT = 3
        private const val TYPE_AUDIO_DATA = 4
        private const val TYPE_FRAME_TIME = 5
        private const val TYPE_PONG = 6
        private const val TYPE_PING = 7
        private const val PING_INTERVAL_NS = 1_000_000_000L
        private const val FLAG_KEYFRAME = 1
        private const val MAX_PACKET = 32 shl 20
    }
}
