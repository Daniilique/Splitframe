package dev.splitframe

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import java.nio.ByteBuffer
import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.tan

/**
 * Forwards stylus input (position, pressure, tilt, barrel button, eraser, hover) to the PC, which
 * replays it as a drawing pen (Windows Ink on Windows).
 *
 * Message (10 bytes): u8 type=4, u16 x, u16 y, u16 pressure (0..65535), i8 tiltX, i8 tiltY (degrees),
 * u8 flags (bit0 contact, bit1 barrel, bit2 eraser, bit3 in range, bit4 drive the PC's mouse instead).
 */
class StylusPen(
    private val videoView: View,
    private val send: (ByteArray) -> Unit,
    /** Ask the PC to move the mouse instead of a drawing pen (for apps that ignore the pen). */
    private val asMouse: Boolean = false,
) {
    private val handler = Handler(Looper.getMainLooper())
    private var inRange = false
    private var inContact = false
    private var lastEventTime = 0L
    private var lastMessage: ByteArray? = null

    /** Tell the PC the pen left, if no events arrive for a while (not every tablet reports hover exit). */
    private val leaveRange = Runnable {
        if (inRange && !inContact) {
            lastMessage?.let { last ->
                // Out of range, but keep "as mouse": without it the PC would switch to a drawing pen.
                send(last.copyOf().also { it[9] = (it[9].toInt() and FLAG_AS_MOUSE).toByte() })
            }
            inRange = false
        }
    }

    /** True while the pen is near the screen, so finger touches (the palm) should be ignored. */
    fun isActive(): Boolean =
        inRange || inContact || SystemClock.uptimeMillis() - lastEventTime < PALM_REJECT_MS

    /** Handles touch and hover events. Returns false if the event isn't from a stylus. */
    fun handle(e: MotionEvent): Boolean {
        val p = (0 until e.pointerCount).firstOrNull { isPen(e, it) } ?: return false
        lastEventTime = SystemClock.uptimeMillis()
        handler.removeCallbacks(leaveRange)

        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> {
                if (e.actionMasked == MotionEvent.ACTION_DOWN || e.actionIndex == p) {
                    inRange = true; inContact = true
                }
                sendSample(e, p, -1)
            }
            MotionEvent.ACTION_MOVE, MotionEvent.ACTION_HOVER_MOVE, MotionEvent.ACTION_HOVER_ENTER -> {
                inRange = true
                // Historical samples make strokes smooth: Android batches several per frame.
                for (h in 0 until e.historySize) sendSample(e, p, h)
                sendSample(e, p, -1)
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP, MotionEvent.ACTION_CANCEL -> {
                if (e.actionMasked != MotionEvent.ACTION_POINTER_UP || e.actionIndex == p) {
                    inContact = false
                }
                sendSample(e, p, -1)
            }
            MotionEvent.ACTION_HOVER_EXIT -> {
                // Android sends HOVER_EXIT right before the pen touches down, so wait a moment
                // before telling the PC the pen has gone.
                handler.postDelayed(leaveRange, HOVER_EXIT_DELAY_MS)
                return true
            }
        }
        if (!inContact) handler.postDelayed(leaveRange, IDLE_LEAVE_MS)
        return true
    }

    private fun sendSample(e: MotionEvent, p: Int, h: Int) {
        val w = videoView.width
        val hgt = videoView.height
        if (w == 0 || hgt == 0) return
        fun axis(a: Int) = if (h < 0) e.getAxisValue(a, p) else e.getHistoricalAxisValue(a, p, h)
        val x = if (h < 0) e.getX(p) else e.getHistoricalX(p, h)
        val y = if (h < 0) e.getY(p) else e.getHistoricalY(p, h)
        val nx = ((x - videoView.left) / w).coerceIn(0f, 1f)
        val ny = ((y - videoView.top) / hgt).coerceIn(0f, 1f)

        val pressure = if (inContact) (axis(MotionEvent.AXIS_PRESSURE).coerceIn(0f, 1f) * 65535).toInt() else 0

        // Android: tilt = angle from perpendicular, orientation = direction the pen leans
        // (0 = toward the top of the screen, +pi/2 = right). Windows wants per-axis tilt, with
        // +X leaning right and +Y leaning toward the user (bottom of the screen).
        val tilt = axis(MotionEvent.AXIS_TILT).coerceIn(0f, 1.55f)
        val orientation = axis(MotionEvent.AXIS_ORIENTATION)
        val t = tan(tilt)
        val tiltX = Math.toDegrees(atan(t * sin(orientation)).toDouble()).toInt()
        val tiltY = Math.toDegrees(atan(-t * cos(orientation)).toDouble()).toInt()

        var flags = 0
        if (inContact) flags = flags or FLAG_CONTACT
        if (e.buttonState and MotionEvent.BUTTON_STYLUS_PRIMARY != 0) flags = flags or FLAG_BARREL
        if (e.getToolType(p) == MotionEvent.TOOL_TYPE_ERASER) flags = flags or FLAG_ERASER
        if (inRange || inContact) flags = flags or FLAG_IN_RANGE
        if (asMouse) flags = flags or FLAG_AS_MOUSE

        val msg = ByteBuffer.allocate(10)
            .put(TYPE_PEN.toByte())
            .putShort((nx * 65535).toInt().toShort())
            .putShort((ny * 65535).toInt().toShort())
            .putShort(pressure.toShort())
            .put(tiltX.coerceIn(-90, 90).toByte())
            .put(tiltY.coerceIn(-90, 90).toByte())
            .put(flags.toByte())
            .array()
        lastMessage = msg
        send(msg)
    }

    /** Some pens report an unknown tool type, so a stylus input source counts too. */
    private fun isPen(e: MotionEvent, i: Int): Boolean = when (e.getToolType(i)) {
        MotionEvent.TOOL_TYPE_STYLUS, MotionEvent.TOOL_TYPE_ERASER -> true
        MotionEvent.TOOL_TYPE_UNKNOWN -> e.isFromSource(InputDevice.SOURCE_STYLUS)
        else -> false
    }

    companion object {
        private const val TYPE_PEN = 4
        private const val FLAG_CONTACT = 1
        private const val FLAG_BARREL = 2
        private const val FLAG_ERASER = 4
        private const val FLAG_IN_RANGE = 8
        private const val FLAG_AS_MOUSE = 16
        private const val HOVER_EXIT_DELAY_MS = 150L
        private const val IDLE_LEAVE_MS = 1500L
        private const val PALM_REJECT_MS = 500L
    }
}
