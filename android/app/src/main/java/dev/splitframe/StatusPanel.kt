package dev.splitframe

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.Gravity
import android.view.View
import android.view.animation.LinearInterpolator
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.abs

/**
 * What the display screen shows before the picture: an animation while connecting, a title, a pairing
 * code when there is one, and a line of detail. Always on black, like the stream.
 */
class StatusPanel(context: Context) : LinearLayout(context) {

    private val link = LinkAnimation(context)
    private val title = TextView(context).apply {
        setTextColor(Color.WHITE)
        textSize = 24f
        typeface = Metro.display(context, 600)
        gravity = Gravity.CENTER
    }
    private val code = TextView(context).apply {
        setTextColor(Color.WHITE)
        textSize = 64f
        typeface = Metro.display(context, 700)
        letterSpacing = 0.06f
        gravity = Gravity.CENTER
    }
    private val detail = TextView(context).apply {
        setTextColor(HINT)
        textSize = 16f
        typeface = Metro.regular
        gravity = Gravity.CENTER
        setLineSpacing(0f, 1.25f)
    }

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER
        val pad = Metro.dp(context, 32)
        setPadding(pad, pad, pad, pad)
        setBackgroundColor(Color.BLACK)
        addView(link, LayoutParams(Metro.dp(context, 232), Metro.dp(context, 64)).apply {
            bottomMargin = Metro.dp(context, 36)
        })
        addView(title, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        addView(code, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
            topMargin = Metro.dp(context, 16)
        })
        addView(detail, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
            topMargin = Metro.dp(context, 12)
        })
    }

    /** Shows [status], or hides the panel for null (the picture is showing). */
    fun show(status: StreamClient.Status?) {
        if (status == null) {
            visibility = GONE
            link.running = false
            return
        }
        visibility = VISIBLE
        title.text = status.title
        code.text = status.code ?: ""
        code.visibility = if (status.code == null) GONE else VISIBLE
        detail.text = status.detail ?: ""
        detail.visibility = if (status.detail == null) GONE else VISIBLE
        link.visibility = if (status.busy) VISIBLE else GONE
        link.running = status.busy
        // Read out as one message, e.g. "Connecting to DESKTOP-STUDIO. Trying again…"
        contentDescription = listOfNotNull(status.title, status.code, status.detail).joinToString(". ")
        announceForAccessibility(contentDescription)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        detail.maxWidth = Metro.dp(context, 520) // short lines, also on wide screens
        title.maxWidth = Metro.dp(context, 640)
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }

    /**
     * A PC and a tablet, outlined, with small red squares running from one to the other: the picture
     * on its way. Runs only while [running] and on screen.
     */
    private class LinkAnimation(context: Context) : View(context) {
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = Metro.dp(context, 2).toFloat()
            color = 0xB3FFFFFF.toInt()
        }
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
        private val rect = RectF()
        private var phase = 0f
        private val animator = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 1400
            repeatCount = ValueAnimator.INFINITE
            interpolator = LinearInterpolator()
            addUpdateListener {
                phase = it.animatedValue as Float
                invalidate()
            }
        }

        init {
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }

        var running = false
            set(value) {
                field = value
                update()
            }

        private fun update() {
            if (running && isAttachedToWindow && visibility == VISIBLE) {
                if (!animator.isStarted) animator.start()
            } else {
                animator.cancel()
            }
        }

        override fun onAttachedToWindow() {
            super.onAttachedToWindow()
            update()
        }

        override fun onDetachedFromWindow() {
            animator.cancel()
            super.onDetachedFromWindow()
        }

        override fun onVisibilityChanged(changedView: View, visibility: Int) {
            super.onVisibilityChanged(changedView, visibility)
            update()
        }

        override fun onDraw(canvas: Canvas) {
            val d = resources.displayMetrics.density
            val h = height.toFloat()
            val mid = h / 2

            // The PC: a monitor on a stand, on the left.
            val pcW = 64 * d
            val pcH = 42 * d
            rect.set(line.strokeWidth, mid - pcH / 2 - 6 * d, pcW, mid + pcH / 2 - 6 * d)
            canvas.drawRoundRect(rect, 5 * d, 5 * d, line)
            canvas.drawLine(pcW / 2, rect.bottom, pcW / 2, rect.bottom + 8 * d, line)
            canvas.drawLine(pcW / 2 - 12 * d, rect.bottom + 8 * d, pcW / 2 + 12 * d, rect.bottom + 8 * d, line)

            // The tablet, on the right.
            val tabW = 44 * d
            val tabH = 56 * d
            rect.set(width - tabW, mid - tabH / 2, width - line.strokeWidth, mid + tabH / 2)
            canvas.drawRoundRect(rect, 7 * d, 7 * d, line)

            // The squares between them: a wave of red passing from left to right.
            val count = 4
            val size = 10 * d
            val left = pcW + 14 * d
            val right = width - tabW - 14 * d
            val step = (right - left - size) / (count - 1)
            val head = phase * (count + 1) - 1f // from before the first square to past the last
            for (i in 0 until count) {
                val glow = (1f - abs(head - i)).coerceIn(0f, 1f)
                fill.color = blend(TRACK, Metro.ACCENT, glow)
                val x = left + i * step
                val grow = size * 0.18f * glow
                rect.set(x - grow, mid - size / 2 - grow, x + size + grow, mid + size / 2 + grow)
                canvas.drawRect(rect, fill)
            }
        }

        private fun blend(from: Int, to: Int, t: Float): Int {
            fun ch(shift: Int) = (((from shr shift) and 0xFF) * (1 - t) + ((to shr shift) and 0xFF) * t).toInt() shl shift
            return ch(24) or ch(16) or ch(8) or ch(0)
        }
    }

    private companion object {
        const val HINT = 0xFFA1A1AA.toInt()
        const val TRACK = 0xFF3F3F46.toInt()
    }
}
