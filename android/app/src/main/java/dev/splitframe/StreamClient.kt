package dev.splitframe

import android.content.Context
import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Build
import android.view.Surface
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocket
import org.json.JSONObject

/**
 * Connects to the host over TLS, sends a one-line JSON "hello" describing this screen, pairs if this PC
 * is new (see [Pairing]), then decodes the H.264 stream straight onto [surface]. Reconnects
 * automatically until [stop] is called, or until the PC refuses this tablet.
 *
 * Client -> host after the hello: 5-byte input messages from [TouchMouse].
 *
 * Wire format (host -> client), repeated:
 *   u8  type    1 = codec config (SPS/PPS), 2 = video frame (one access unit),
 *               3 = audio format (JSON), 4 = audio data (PCM) -> [AudioPlayer],
 *               5 = next frame's host timestamp (u64 ms), 6 = pong (u32 echo, u64 host ms) -> [stats],
 *               8 = notice (JSON), 10 = text copied on the PC -> [ClipboardSync]
 * Client -> host also includes a ping (type 7, u32 client ms) once a second, and type 10 (u32 length,
 * UTF-8 text) for text copied on the tablet.
 *   u8  flags   bit 0 = keyframe
 *   u32 length  big-endian
 *   ... payload, Annex-B (00 00 00 01 start codes)
 */
class StreamClient(
    private val context: Context,
    private val host: String,
    private val pcName: String,
    private val port: Int,
    private val surface: Surface,
    private val width: Int,
    private val height: Int,
    private val hello: JSONObject,
    private val listener: Listener,
) {
    /**
     * What to show before the picture: a [title], an optional pairing [code] and line of [detail], and
     * whether it's still working on it ([busy]: shows the connecting animation).
     */
    class Status(val title: String, val detail: String? = null, val code: String? = null, val busy: Boolean = true)

    interface Listener {
        /** What to show over the screen, or null to hide it (video is playing). */
        fun onStatus(status: Status?)
        fun onVideoSize(width: Int, height: Int)
        /** The PC says the network can't keep up with the bitrate, so it skips frames to stay live. */
        fun onNetworkBehind() {}
        /** Connected to a PC that shares the clipboard (and the hello asked for it): [sendClipboard] works now. */
        fun onClipboardReady() {}
        /** Text copied on the PC. */
        fun onClipboard(text: String) {}
    }

    @Volatile private var running = false
    @Volatile private var socket: Socket? = null
    @Volatile private var inputQueue: LinkedBlockingQueue<ByteArray>? = null
    @Volatile private var clipboardShared = false
    private var thread: Thread? = null

    /** Live statistics for the overlay. */
    val stats = StreamStats()

    /** Queue an input message for the host. Dropped while not connected. Safe from any thread. */
    fun sendInput(message: ByteArray) {
        inputQueue?.offer(message)
    }

    /** Sends text copied on this tablet to the PC's clipboard. False if it can't now (not connected, or the
     *  PC doesn't share the clipboard). */
    val clipboardReady: Boolean get() = clipboardShared && inputQueue != null

    fun sendClipboard(text: String): Boolean {
        val queue = inputQueue ?: return false
        if (!clipboardShared) return false
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (bytes.size > ClipboardSync.LIMIT_BYTES) return false
        return queue.offer(java.nio.ByteBuffer.allocate(5 + bytes.size).put(TYPE_CLIPBOARD.toByte())
            .putInt(bytes.size).put(bytes).array())
    }

    /**
     * Wi-Fi power saving batches incoming packets, adding delay and stutter. This lock turns it off
     * while streaming (low-latency mode on Android 10+, which also applies only while the screen is on).
     */
    private val wifiLock = (context.getSystemService(Context.WIFI_SERVICE) as? android.net.wifi.WifiManager)
        ?.createWifiLock(
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) android.net.wifi.WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            else @Suppress("DEPRECATION") android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF,
            "Splitframe:stream")
        ?.apply { setReferenceCounted(false) }

    fun start() {
        running = true
        try { wifiLock?.acquire() } catch (_: RuntimeException) {}
        thread = Thread(::runLoop, "stream-client").also { it.start() }
    }

    fun stop() {
        running = false
        try { wifiLock?.release() } catch (_: RuntimeException) {}
        try { socket?.close() } catch (_: IOException) {}
        thread?.interrupt()
        thread?.join(2000)
        thread = null
    }

    /** The PC said no: retrying won't help until the user does something. */
    private class Refused(message: String) : IOException(message)

    /** The picture showed in this run: a later connection is a reconnection. */
    @Volatile private var streamed = false

    private val overUsb = pcName == USB_PC // its name isn't known

    /** The PC's name, at the start of a sentence. */
    private val name get() = if (overUsb) context.getString(R.string.the_pc) else pcName

    private fun runLoop() {
        var problem: String? = null // why the last try failed, shown while trying again
        while (running) {
            listener.onStatus(Status(
                when {
                    overUsb -> context.getString(if (streamed) R.string.reconnecting_usb else R.string.connecting_usb)
                    else -> context.getString(if (streamed) R.string.reconnecting else R.string.connecting, pcName)
                },
                problem?.let { it + "\n" + context.getString(R.string.trying_again) }
                    ?: if (pcName == host || overUsb) null else host))
            try {
                session()
                problem = null
            } catch (e: Refused) {
                if (running) listener.onStatus(Status(e.message ?: context.getString(R.string.refused),
                    context.getString(R.string.refused_text), busy = false))
                break
            } catch (e: Exception) {
                problem = reason(e)
            }
            if (!running) break
            try { Thread.sleep(1000) } catch (_: InterruptedException) { break }
        }
    }

    /** Why a try failed, in words for people rather than the system's error text. */
    private fun reason(e: Exception): String {
        val unreachable = context.getString(SettingsActivity.perDevice(context, R.string.unreachable_tablet, R.string.unreachable_phone), name)
        return when (e) {
            is java.net.ConnectException -> if (e.message?.contains("ECONNREFUSED") == true)
                context.getString(R.string.not_answering, name)
            else unreachable
            is java.net.NoRouteToHostException -> unreachable
            is java.net.UnknownHostException -> context.getString(R.string.address_not_found, host)
            is SocketTimeoutException -> context.getString(R.string.stopped_answering, name)
            else -> e.message?.replaceFirstChar { it.uppercase() } ?: context.getString(R.string.connection_failed)
        }
    }

    private fun session() {
        val plain = Socket()
        socket = plain // stop() closes this one: that also ends a read blocked inside TLS
        plain.use {
            plain.tcpNoDelay = true
            plain.receiveBufferSize = 1 shl 20
            plain.connect(InetSocketAddress(host, port), 3000)
            if (!running) return
            val sock = Pairing.socketFactory.createSocket(plain, host, port, true) as SSLSocket
            sock.soTimeout = HANDSHAKE_TIMEOUT_MS
            try {
                sock.startHandshake()
            } catch (e: IOException) {
                if (e !is SSLException && e !is SocketTimeoutException) throw e
                throw IOException(context.getString(R.string.not_secure))
            }
            val fingerprint = Pairing.fingerprint(sock.session.peerCertificates[0])
            val out = BufferedOutputStream(sock.outputStream, 1 shl 14)
            val input = DataInputStream(BufferedInputStream(sock.inputStream, 1 shl 16))
            val features = authorize(fingerprint, out, input, sock)
            // The PC answers the ping sent every second, so silence this long means it's gone (asleep, off,
            // off the network) even if no error arrives: without a timeout the picture would just freeze.
            sock.soTimeout = READ_TIMEOUT_MS
            if (!running) return
            listener.onStatus(Status(context.getString(R.string.starting_picture), if (overUsb) null else pcName))
            stats.reset()

            // A decoder from the previous connection (e.g. before a rotation) may still be on the surface:
            // a second one can't attach until it lets go.
            if (!surfaceInUse.tryAcquire(SURFACE_WAIT_S, TimeUnit.SECONDS)) {
                throw IOException(context.getString(R.string.still_closing))
            }
            val codec = try {
                createDecoder()
            } catch (e: Exception) {
                surfaceInUse.release()
                throw e
            }

            val active = AtomicBoolean(true)
            val output = Thread({ drainOutput(codec, active) }, "decoder-output")
            output.start()
            val queue = LinkedBlockingQueue<ByteArray>()
            val sender = Thread({ sendLoop(out, queue, active, features) }, "input-sender")
            sender.start()
            inputQueue = queue
            if (features.clipboard && hello.optBoolean("clipboard")) {
                clipboardShared = true
                listener.onClipboardReady()
            }
            var audio: AudioPlayer? = null
            try {
                feedInput(codec, input) { type, data ->
                    if (type == TYPE_AUDIO_FORMAT) {
                        val player = audio ?: AudioPlayer()
                        audio = try {
                            player.configure(String(data))
                            player
                        } catch (e: Exception) {
                            // E.g. a sample rate this device can't play: keep the picture, without sound.
                            player.release()
                            null
                        }
                    } else {
                        audio?.enqueue(data)
                    }
                }
            } finally {
                audio?.release()
                clipboardShared = false
                inputQueue = null
                active.set(false)
                // stop() interrupts this thread: clear that while cleaning up, or join() would throw at once and
                // the decoder would stay on the surface until garbage collection.
                val interrupted = Thread.interrupted()
                try {
                    output.join(1000)
                    sender.join(1000)
                } catch (_: InterruptedException) {}
                try { codec.stop() } catch (_: Exception) {}
                codec.release()
                surfaceInUse.release()
                if (interrupted) Thread.currentThread().interrupt()
            }
        }
    }

    /**
     * The H.264 decoder, set up for the lowest delay. Android's own low-latency flag (Android 11+) only
     * reaches decoders that declare support for it, so the chip makers' own switches are set too; a
     * decoder ignores keys it doesn't know. If a decoder refuses them anyway, it's set up without.
     */
    private fun createDecoder(): MediaCodec {
        val codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
        fun format(tuned: Boolean) = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height).apply {
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, maxOf(width * height, 1 shl 20))
            setInteger(MediaFormat.KEY_PRIORITY, 0) // realtime
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            if (!tuned) return@apply
            val name = codec.name.lowercase()
            when {
                name.contains("qcom") || name.contains("qti") -> { // Qualcomm
                    setInteger("vendor.qti-ext-dec-low-latency.enable", 1)
                    setInteger("vendor.qti-ext-dec-picture-order.enable", 1) // output in decode order, no waiting
                    // Run the decoder at full clock speed instead of pacing it for normal video playback.
                    setInteger(MediaFormat.KEY_OPERATING_RATE, Short.MAX_VALUE.toInt())
                }
                name.contains("exynos") -> setInteger("vendor.rtc-ext-dec-low-latency.enable", 1) // Samsung
                name.contains("hisi") -> { // Huawei
                    setInteger("vendor.hisi-ext-low-latency-video-dec.video-scene-for-low-latency-req", 1)
                    setInteger("vendor.hisi-ext-low-latency-video-dec.video-scene-for-low-latency-rdy", -1)
                }
                name.contains("amlogic") -> setInteger("vendor.low-latency.enable", 1)
                name.contains("mtk") || name.contains("mediatek") -> setInteger("vendor.mtk.vdec.low-latency.enable", 1)
            }
        }
        try {
            try {
                codec.configure(format(tuned = true), surface, null, 0)
            } catch (e: RuntimeException) {
                codec.reset()
                codec.configure(format(tuned = false), surface, null, 0)
            }
            codec.start()
        } catch (e: RuntimeException) {
            codec.release()
            throw e
        }
        return codec
    }

    /**
     * Shows the PC who this is: the secret for this PC if there is one, else pair. Returns once the PC
     * lets this tablet in; throws [Refused] if it won't.
     */
    /** What the PC takes beyond the first protocol: lag reports (automatic quality), decode reports (frame
     *  rate), the clipboard. */
    private class Features(val lagReports: Boolean, val decodeReports: Boolean, val clipboard: Boolean)

    /** Pairs or proves it's paired. Returns what the PC's answer says it takes. */
    private fun authorize(fingerprint: String, out: OutputStream, input: DataInputStream, sock: SSLSocket): Features {
        val id = Pairing.tabletId(context)
        val nonce = Pairing.randomBytes(16)
        val request = JSONObject(hello.toString())
            .put("id", id)
            .put("commit", Pairing.commitment(nonce)) // in case the PC has forgotten this tablet
        // The secret goes only to the PC it came from: the one with this certificate.
        Pairing.secret(context, fingerprint)?.let { request.put("secret", it) }
        sendLine(out, request)
        var reply = readLine(input)
        if (reply.optString("status") == "pairing") {
            val hostNonce = Pairing.unhex(reply.optString("nonce"))
            if (hostNonce.size < 16) throw IOException(context.getString(R.string.pairing_failed))
            sendLine(out, JSONObject().put("nonce", Pairing.hex(nonce)))
            val code = Pairing.code(fingerprint, id, nonce, hostNonce)
            listener.onStatus(Status(context.getString(R.string.pair_title, pcName),
                context.getString(R.string.pair_text),
                code = code, busy = false))
            sock.soTimeout = PAIRING_TIMEOUT_MS
            reply = readLine(input)
        }
        // The PC's own name (hosts from 0.13.3): over USB the app doesn't know it (USB_PC).
        val name = reply.optString("pc_name").trim().take(80).ifEmpty { pcName }
        when (reply.optString("status")) {
            "ok" -> if (reply.has("pc_name")) Pairing.rename(context, fingerprint, name)
            "paired" -> {
                val secret = reply.optString("secret")
                if (secret.isEmpty()) throw IOException(context.getString(R.string.pairing_failed))
                Pairing.save(context, fingerprint, secret, name)
            }
            "denied" -> throw Refused(context.getString(
                SettingsActivity.perDevice(context, R.string.denied_tablet, R.string.denied_phone), name))
            "error" -> throw Refused(reply.optString("message").ifEmpty { context.getString(R.string.refused) })
            else -> throw IOException(context.getString(R.string.bad_answer))
        }
        return Features(reply.optBoolean("lag_reports"), reply.optBoolean("decode_reports"),
            reply.optBoolean("clipboard"))
    }

    private fun sendLine(out: OutputStream, json: JSONObject) {
        out.write((json.toString() + "\n").toByteArray())
        out.flush()
    }

    private fun readLine(input: DataInputStream): JSONObject {
        val line = ByteArrayOutputStream()
        while (true) {
            val b = input.read()
            if (b < 0) throw IOException(context.getString(R.string.pc_closed))
            if (b == '\n'.code) break
            if (line.size() > MAX_LINE) throw IOException(context.getString(R.string.bad_answer))
            line.write(b)
        }
        return JSONObject(line.toString("UTF-8"))
    }

    private fun feedInput(codec: MediaCodec, input: DataInputStream, onAudio: (Int, ByteArray) -> Unit) {
        var buf = ByteArray(1 shl 18)
        var nextFrameStamp: Long? = null
        var catchingUp = false
        while (running) {
            val type = input.readUnsignedByte()
            val flags = input.readUnsignedByte()
            val length = input.readInt()
            if (length < 0 || length > MAX_PACKET) throw IOException(context.getString(R.string.bad_answer))
            if (type == TYPE_FRAME_TIME || type == TYPE_PONG) {
                if (length < 8) throw IOException(context.getString(R.string.bad_answer))
                if (buf.size < length) buf = ByteArray(length)
                input.readFully(buf, 0, length)
                val bb = java.nio.ByteBuffer.wrap(buf, 0, length)
                if (type == TYPE_FRAME_TIME) nextFrameStamp = bb.getLong()
                else stats.onPong(bb.getInt(), bb.getLong())
                continue
            }
            if (type == TYPE_NOTICE) {
                val data = ByteArray(length)
                input.readFully(data)
                try {
                    val notice = JSONObject(String(data))
                    if (notice.optBoolean("behind")) listener.onNetworkBehind()
                    if (notice.has("bitrate")) stats.onTargetBitrate(notice.optLong("bitrate"))
                    if (notice.has("fps")) stats.onTargetFps(notice.optInt("fps"))
                } catch (_: org.json.JSONException) {}
                continue
            }
            if (type == TYPE_CLIPBOARD) {
                val data = ByteArray(length)
                input.readFully(data)
                listener.onClipboard(String(data, Charsets.UTF_8))
                continue
            }
            if (type == TYPE_AUDIO_FORMAT || type == TYPE_AUDIO_DATA) {
                val data = ByteArray(length) // handed to the audio thread, so not the shared buffer
                input.readFully(data)
                onAudio(type, data)
                continue
            }
            if (type != TYPE_CONFIG && type != TYPE_FRAME) { // unknown: skip, for forward compatibility
                var left = length // skipBytes may skip less than asked
                while (left > 0) {
                    val skipped = input.skipBytes(left)
                    if (skipped > 0) left -= skipped
                    else { input.readUnsignedByte(); left-- } // throws at the end of the stream
                }
                continue
            }
            if (buf.size < length) buf = ByteArray(length)
            input.readFully(buf, 0, length)
            val arrivalUs = System.nanoTime() / 1000
            stats.onVideoBytes(length)
            if (type == TYPE_FRAME) {
                // Far behind (frames waited in the network's buffers, or this tablet decodes slower than they
                // come): drop frames unseen until the next keyframe. Reading without decoding empties those
                // buffers fast; the PC can't reach them. The frames after a keyframe depend on it, so a
                // keyframe always goes to the decoder.
                val stamp = nextFrameStamp
                if (flags and FLAG_KEYFRAME != 0) {
                    catchingUp = false
                } else if (!catchingUp && stamp != null && (stats.behindMs(arrivalUs, stamp) ?: 0.0) > CATCH_UP_MS) {
                    catchingUp = true
                }
                if (catchingUp) {
                    nextFrameStamp = null
                    stats.onFrameDropped()
                    continue
                }
            }

            var index: Int
            val waitStart = System.nanoTime()
            do {
                index = codec.dequeueInputBuffer(100_000)
                if (!running) return
            } while (index < 0)
            stats.onDecoderWait(System.nanoTime() - waitStart) // ~0 unless the decoder is behind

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

    private fun sendLoop(
        out: java.io.OutputStream, queue: LinkedBlockingQueue<ByteArray>, active: AtomicBoolean, features: Features,
    ) {
        try {
            var nextPing = 0L
            var nextReport = System.nanoTime() + LAG_REPORT_INTERVAL_NS
            // Not in the first seconds: the decoder is still starting, and the first frames are the biggest.
            var nextDecodeReport = System.nanoTime() + DECODE_SETTLE_NS
            var behindWindows = 0 // in a row, the decoder couldn't keep up
            var decodedSum = 0.0
            while (active.get()) {
                val now = System.nanoTime()
                if (now >= nextPing) {
                    out.write(java.nio.ByteBuffer.allocate(5).put(TYPE_PING.toByte()).putInt(stats.pingTime()).array())
                    out.flush()
                    nextPing = now + PING_INTERVAL_NS
                }
                if (now >= nextReport) {
                    // Is the decoder the bottleneck? Then frames wait for its input buffers. Over two windows
                    // in a row, what it decoded is about as fast as it goes: the PC streams fewer frames.
                    val (waiting, decoded) = stats.takeDecoderWindow()
                    val decoderBehind = waiting > DECODER_BEHIND
                    if (decoderBehind && now >= nextDecodeReport) {
                        behindWindows++
                        decodedSum += decoded
                    } else {
                        behindWindows = 0
                        decodedSum = 0.0
                    }
                    if (behindWindows >= 2) {
                        val fps = (decodedSum / behindWindows).toInt().coerceIn(1, 1000)
                        rememberDecodeFps(context, width, height, fps)
                        if (features.decodeReports && now >= nextDecodeReport) {
                            out.write(java.nio.ByteBuffer.allocate(5).put(TYPE_DECODE.toByte())
                                .putShort(fps.toShort()).putShort(0).array())
                            out.flush()
                            nextDecodeReport = now + DECODE_REPORT_INTERVAL_NS
                        }
                        behindWindows = 0
                        decodedSum = 0.0
                    }
                    // How late frames arrive: the PC lowers the bitrate if they're getting later. Not while
                    // the decoder is behind: then they're late because of it, not the network.
                    val lag = stats.takeLagMs()
                    if (features.lagReports && lag != null && !decoderBehind) {
                        out.write(java.nio.ByteBuffer.allocate(5).put(TYPE_LAG.toByte()).putInt(lag).array())
                        out.flush()
                    }
                    nextReport = now + LAG_REPORT_INTERVAL_NS
                }
                val first = queue.poll(100, TimeUnit.MILLISECONDS) ?: continue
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
        fun formatChanged() {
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
        try {
            while (active.get()) {
                var index = codec.dequeueOutputBuffer(info, 10_000)
                if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) formatChanged()
                if (index < 0) continue
                // If several frames are ready at once (after a hiccup), show only the newest: queued
                // for the screen, each would wait a refresh for the one before it.
                var pts = info.presentationTimeUs
                var formatChange = false
                while (true) {
                    val newer = codec.dequeueOutputBuffer(info, 0)
                    if (newer == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) formatChange = true
                    if (newer < 0) break
                    codec.releaseOutputBuffer(index, false)
                    stats.onFrameSkipped(pts)
                    index = newer
                    pts = info.presentationTimeUs
                }
                // Render immediately: no frame pacing, lowest latency.
                codec.releaseOutputBuffer(index, true)
                stats.onFrameRendered(pts)
                if (firstFrame) {
                    firstFrame = false
                    streamed = true
                    listener.onStatus(null)
                }
                if (formatChange) formatChanged()
            }
        } catch (_: IllegalStateException) {
            // Codec was stopped underneath us; session is ending.
        }
    }

    companion object {
        /** In place of a name, for the PC on the USB cable. Not shown. */
        const val USB_PC = "this PC"
        /** Held while a decoder is attached to the display surface (one at a time; see session()). */
        private val surfaceInUse = java.util.concurrent.Semaphore(1)
        private const val SURFACE_WAIT_S = 5L
        private const val TYPE_CONFIG = 1
        private const val TYPE_FRAME = 2
        private const val TYPE_AUDIO_FORMAT = 3
        private const val TYPE_AUDIO_DATA = 4
        private const val TYPE_FRAME_TIME = 5
        private const val TYPE_PONG = 6
        private const val TYPE_PING = 7
        private const val TYPE_NOTICE = 8
        private const val TYPE_LAG = 8 // client -> host
        private const val TYPE_DECODE = 9 // client -> host
        private const val TYPE_CLIPBOARD = 10 // both ways: copied text, UTF-8 (client -> host: u32 length first)
        private const val DECODE_REPORT_INTERVAL_NS = 3_000_000_000L
        private const val DECODE_SETTLE_NS = 3_000_000_000L
        /** Share of the time frames wait for the decoder above which it's the bottleneck. */
        private const val DECODER_BEHIND = 0.25
        private const val DECODE_FPS_KEEP_MS = 7 * 24 * 3600 * 1000L

        /**
         * How many frames a second this tablet decoded at [width]×[height] when it couldn't keep up, if
         * that was in the last week (0 otherwise). Sent in the hello, so the PC starts at a rate it can show.
         */
        fun rememberedDecodeFps(context: Context, width: Int, height: Int): Int {
            val p = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
            val at = p.getLong("decode_fps_at_${width}x$height", 0)
            if (System.currentTimeMillis() - at > DECODE_FPS_KEEP_MS) return 0
            return p.getInt("decode_fps_${width}x$height", 0)
        }

        private fun rememberDecodeFps(context: Context, width: Int, height: Int, fps: Int) {
            context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit()
                .putInt("decode_fps_${width}x$height", fps)
                .putLong("decode_fps_at_${width}x$height", System.currentTimeMillis())
                .apply()
        }
        private const val PING_INTERVAL_NS = 1_000_000_000L
        private const val LAG_REPORT_INTERVAL_NS = 500_000_000L
        private const val CATCH_UP_MS = 1000.0
        private const val FLAG_KEYFRAME = 1
        private const val MAX_PACKET = 32 shl 20
        private const val MAX_LINE = 4096
        private const val HANDSHAKE_TIMEOUT_MS = 10_000
        private const val READ_TIMEOUT_MS = 10_000
        private const val PAIRING_TIMEOUT_MS = 150_000 // the PC waits 2 minutes for the user
    }
}
