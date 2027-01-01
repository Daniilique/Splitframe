package dev.splitframe

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import java.nio.ByteBuffer
import kotlin.math.abs
import kotlin.math.hypot

/**
 * Turns touches into mouse commands for the PC.
 *
 *  - tap                 -> left click (double-tap = double-click)
 *  - drag                -> left-button drag
 *  - long press          -> right click
 *  - two-finger drag     -> scroll (vertical + horizontal, "natural" direction)
 *  - pinch               -> [zoom] the picture; it also follows the two fingers
 *  - two-finger tap      -> right click
 *  - two-finger hold     -> [onTwoFingerHold] (toggles the keyboard)
 *  - stylus              -> handed to [pen]; finger touches are ignored while the pen is near (palm)
 *
 * No gesture has three or more fingers: many devices keep those for themselves, e.g. for screenshots.
 *
 * Positions are normalized to 0..65535 across the picture where it is now (letterboxed, zoomed), so
 * touches on the black bars clamp to the monitor edge.
 *
 * Messages are 5 bytes: u8 type, then 4 bytes of payload (big-endian):
 *   1 MOVE   u16 x, u16 y
 *   2 BUTTON u8 button (0 left, 1 right, 2 middle), u8 down (1/0), 2 bytes padding
 *   3 WHEEL  i16 vertical, i16 horizontal (120 = one notch)
 */
class TouchMouse(
    videoView: View,
    private val zoom: Zoom,
    private val send: (ByteArray) -> Unit,
    penAsMouse: Boolean = false,
) : View.OnTouchListener, View.OnHoverListener {

    private enum class State { IDLE, PENDING, DRAGGING, LONG_PRESSED, SCROLLING, ZOOMING, ENDING, IGNORED }

    var onTwoFingerHold: (() -> Unit)? = null

    val pen = StylusPen(zoom, send, penAsMouse)

    private val handler = Handler(Looper.getMainLooper())
    private val slop = ViewConfiguration.get(videoView.context).scaledTouchSlop.toFloat()
    private val notchPx = 40 * videoView.resources.displayMetrics.density

    private var state = State.IDLE
    private var downX = 0f
    private var downY = 0f
    private var downTime = 0L
    private var pointX = 0
    private var pointY = 0

    // Two fingers: scrolling or zooming, decided once they have moved enough ([scrollMoved]: it's scrolling)
    private var lastCx = 0f
    private var lastCy = 0f
    private var startCx = 0f
    private var startCy = 0f
    private var scrollAccV = 0f
    private var scrollAccH = 0f
    private var scrollMoved = false
    private var startSpan = 0f
    private var lastSpan = 0f
    private val pinchSlop = 16 * videoView.resources.displayMetrics.density

    // Double-click helper: reuse the previous tap's position so Windows sees the same spot.
    private var lastTapTime = 0L
    private var lastTapX = 0
    private var lastTapY = 0

    private val longPress = Runnable {
        if (state == State.PENDING) {
            click(BUTTON_RIGHT)
            state = State.LONG_PRESSED
        }
    }

    private val twoFingerHold = Runnable {
        if (state == State.SCROLLING && !scrollMoved) {
            state = State.ENDING // lifting the fingers isn't a right click
            onTwoFingerHold?.invoke()
        }
    }

    private fun cancelHolds() {
        handler.removeCallbacks(longPress)
        handler.removeCallbacks(twoFingerHold)
    }

    override fun onHover(v: View, e: MotionEvent): Boolean = pen.handle(e)

    override fun onTouch(v: View, e: MotionEvent): Boolean {
        if (pen.handle(e)) {
            // A pen joined a finger gesture: end the finger gesture cleanly.
            if (state != State.IDLE && state != State.IGNORED) {
                cancelHolds()
                if (state == State.DRAGGING) sendButton(BUTTON_LEFT, false)
                state = State.IGNORED
            }
            return true
        }
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> if (pen.isActive()) {
                state = State.IGNORED // palm resting while writing
            } else {
                state = State.PENDING
                downX = e.x; downY = e.y
                downTime = SystemClock.uptimeMillis()
                moveTo(e.x, e.y)
                handler.postDelayed(longPress, ViewConfiguration.getLongPressTimeout().toLong())
            }

            MotionEvent.ACTION_POINTER_DOWN -> {
                if (state == State.SCROLLING && !scrollMoved) { // a third finger: neither a tap nor a hold with two
                    cancelHolds()
                    state = State.ENDING
                } else if (state == State.PENDING && e.pointerCount == 2) {
                    handler.removeCallbacks(longPress)
                    state = State.SCROLLING
                    lastCx = centroidX(e); lastCy = centroidY(e)
                    startCx = lastCx; startCy = lastCy
                    startSpan = span(e); lastSpan = startSpan
                    scrollAccV = 0f; scrollAccH = 0f
                    scrollMoved = false
                    handler.postDelayed(twoFingerHold, TWO_FINGER_HOLD_MS)
                }
            }

            MotionEvent.ACTION_MOVE -> when (state) {
                State.PENDING -> if (hypot(e.x - downX, e.y - downY) > slop) {
                    handler.removeCallbacks(longPress)
                    state = State.DRAGGING
                    sendButton(BUTTON_LEFT, true)
                    moveTo(e.x, e.y)
                }
                State.DRAGGING -> moveTo(e.x, e.y)
                State.SCROLLING -> if (e.pointerCount >= 2) twoFingers(e)
                State.ZOOMING -> if (e.pointerCount >= 2) pinch(e)
                else -> {}
            }

            MotionEvent.ACTION_POINTER_UP -> {
                handler.removeCallbacks(twoFingerHold)
                // Once a finger lifts, the gesture is over: ignore the remaining finger.
                if (state == State.SCROLLING) {
                    if (!scrollMoved && SystemClock.uptimeMillis() - downTime < TWO_FINGER_TAP_MS) {
                        click(BUTTON_RIGHT)
                    }
                    state = State.ENDING
                } else if (state == State.ZOOMING) {
                    zoom.settle()
                    state = State.ENDING
                }
            }

            MotionEvent.ACTION_UP -> {
                cancelHolds()
                when (state) {
                    State.PENDING -> tap()
                    State.DRAGGING -> {
                        moveTo(e.x, e.y)
                        sendButton(BUTTON_LEFT, false)
                    }
                    else -> {}
                }
                state = State.IDLE
            }

            MotionEvent.ACTION_CANCEL -> {
                cancelHolds()
                if (state == State.DRAGGING) sendButton(BUTTON_LEFT, false)
                if (state == State.ZOOMING) zoom.settle()
                state = State.IDLE
            }
        }
        return true
    }

    private fun tap() {
        val now = SystemClock.uptimeMillis()
        val dc = ViewConfiguration.getDoubleTapTimeout()
        if (now - lastTapTime < dc &&
            abs(pointX - lastTapX) < DOUBLE_TAP_SNAP && abs(pointY - lastTapY) < DOUBLE_TAP_SNAP
        ) {
            sendMove(lastTapX, lastTapY)
        } else {
            lastTapX = pointX; lastTapY = pointY
        }
        lastTapTime = now
        click(BUTTON_LEFT)
    }

    /** Until the fingers have moved enough to tell: spreading them is a pinch, going the same way is a scroll. */
    private fun twoFingers(e: MotionEvent) {
        if (!scrollMoved) {
            val spread = abs(span(e) - startSpan)
            val moved = hypot(centroidX(e) - startCx, centroidY(e) - startCy)
            if (spread > pinchSlop && spread > moved) {
                handler.removeCallbacks(twoFingerHold)
                state = State.ZOOMING
                lastCx = centroidX(e); lastCy = centroidY(e)
                lastSpan = span(e)
                return
            }
            if (moved <= slop) return
            handler.removeCallbacks(twoFingerHold)
            scrollMoved = true
        }
        scroll(e)
    }

    private fun pinch(e: MotionEvent) {
        val cx = centroidX(e)
        val cy = centroidY(e)
        val now = span(e)
        zoom.pinch(now / lastSpan, lastCx, lastCy, cx, cy)
        lastCx = cx; lastCy = cy
        lastSpan = now
    }

    private fun scroll(e: MotionEvent) {
        val cx = centroidX(e)
        val cy = centroidY(e)
        val dx = cx - lastCx
        val dy = cy - lastCy
        lastCx = cx; lastCy = cy

        // Natural scrolling: content follows the fingers.
        scrollAccV += dy / notchPx * WHEEL_DELTA
        scrollAccH += -dx / notchPx * WHEEL_DELTA
        val v = scrollAccV.toInt()
        val h = scrollAccH.toInt()
        if (v != 0 || h != 0) {
            scrollAccV -= v; scrollAccH -= h
            send(msg(TYPE_WHEEL) { putShort(v.coerceIn(-32768, 32767).toShort()); putShort(h.coerceIn(-32768, 32767).toShort()) })
        }
    }

    private fun moveTo(x: Float, y: Float) {
        sendMove((zoom.pictureX(x) * 65535).toInt(), (zoom.pictureY(y) * 65535).toInt())
    }

    private fun sendMove(x: Int, y: Int) {
        pointX = x; pointY = y
        send(msg(TYPE_MOVE) { putShort(x.toShort()); putShort(y.toShort()) })
    }

    private fun click(button: Int) {
        sendButton(button, true)
        sendButton(button, false)
    }

    private fun sendButton(button: Int, down: Boolean) =
        send(msg(TYPE_BUTTON) { put(button.toByte()); put(if (down) 1 else 0); putShort(0) })

    private inline fun msg(type: Int, body: ByteBuffer.() -> Unit): ByteArray =
        ByteBuffer.allocate(5).apply { put(type.toByte()); body() }.array()

    private fun centroidX(e: MotionEvent) = (e.getX(0) + e.getX(1)) / 2
    private fun centroidY(e: MotionEvent) = (e.getY(0) + e.getY(1)) / 2
    private fun span(e: MotionEvent) = hypot(e.getX(0) - e.getX(1), e.getY(0) - e.getY(1)).coerceAtLeast(1f)

    companion object {
        private const val TYPE_MOVE = 1
        private const val TYPE_BUTTON = 2
        private const val TYPE_WHEEL = 3
        private const val BUTTON_LEFT = 0
        private const val BUTTON_RIGHT = 1
        private const val WHEEL_DELTA = 120f
        private const val TWO_FINGER_TAP_MS = 300
        private const val TWO_FINGER_HOLD_MS = 500L     // well after the longest two-finger tap
        private const val DOUBLE_TAP_SNAP = 1500 // in 0..65535 units (~2% of the screen)
    }
}
