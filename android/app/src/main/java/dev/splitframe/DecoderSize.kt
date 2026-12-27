package dev.splitframe

import android.media.MediaCodecInfo.VideoCapabilities
import android.media.MediaCodecList
import android.media.MediaFormat

/**
 * The size to stream at. Some tablets have a screen larger than their H.264 decoder takes (Lenovo TB336ZU:
 * a 2560×1600 screen, a decoder up to 2560×1440). Setting such a decoder up at the screen's size fails, so
 * the PC is asked for a smaller picture of the same shape, which the screen scales up.
 */
object DecoderSize {
    /** [maxFps] is what the decoder manages at this size; 0 when the size is the screen's own. */
    class Size(val width: Int, val height: Int, val maxFps: Int)

    fun forScreen(width: Int, height: Int): Size {
        val full = Size(width, height, 0)
        val video = try {
            capabilities()
        } catch (_: RuntimeException) {
            null
        } ?: return full
        if (fps(video, width, height) != null) return full
        val smaller = SCALES.mapNotNull { (n, d) ->
            val w = width * n / d / 8 * 8
            val h = height * n / d / 8 * 8
            fps(video, w, h)?.let { Size(w, h, it) }
        }
        // The largest that's still smooth, or else the largest that works at all.
        return smaller.firstOrNull { it.maxFps >= SMOOTH_FPS } ?: smaller.firstOrNull() ?: full
    }

    /** Of the decoder MediaCodec.createDecoderByType picks: the first in the list. */
    private fun capabilities(): VideoCapabilities? =
        MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos
            .firstOrNull { !it.isEncoder && MediaFormat.MIMETYPE_VIDEO_AVC in it.supportedTypes }
            ?.getCapabilitiesForType(MediaFormat.MIMETYPE_VIDEO_AVC)?.videoCapabilities

    /** Frames a second the decoder manages at this size, or null if it doesn't take it. Limits are listed for
     *  landscape, and not every decoder says that it takes the same size upright too. */
    private fun fps(video: VideoCapabilities, width: Int, height: Int): Int? {
        val (w, h) = when {
            video.isSizeSupported(width, height) -> width to height
            video.isSizeSupported(height, width) -> height to width
            else -> return null
        }
        return video.getSupportedFrameRatesFor(w, h).upper.toInt()
    }

    private const val SMOOTH_FPS = 50
    private val SCALES = listOf(15 to 16, 9 to 10, 7 to 8, 5 to 6, 4 to 5, 3 to 4, 2 to 3, 5 to 8, 1 to 2)
}
