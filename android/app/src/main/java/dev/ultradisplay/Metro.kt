package dev.ultradisplay

import android.app.Activity
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Build
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The app's look: Metro (flat, square, black and one accent color, big light lowercase headings).
 * No rounded corners anywhere: every background here is a plain rectangle.
 */
object Metro {
    const val ACCENT = 0xFF0078D7.toInt()          // Windows blue
    const val ACCENT_PRESSED = 0xFF3393DF.toInt()
    const val TILE = 0xFF262626.toInt()            // secondary tiles, keys
    const val TILE_PRESSED = 0xFF404040.toInt()
    const val BORDER = 0xFF7A7A7A.toInt()          // unselected outlines
    const val HINT = 0xFFA0A0A0.toInt()            // secondary text

    val light: Typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
    val regular: Typeface = Typeface.create("sans-serif", Typeface.NORMAL)
    val bold: Typeface = Typeface.create("sans-serif", Typeface.BOLD)

    fun dp(context: Context, v: Int) = (v * context.resources.displayMetrics.density).toInt()

    /** A flat fill that changes color while pressed or focused. */
    fun flat(color: Int, pressed: Int): Drawable = StateListDrawable().apply {
        addState(intArrayOf(android.R.attr.state_pressed), ColorDrawable(pressed))
        addState(intArrayOf(android.R.attr.state_focused), ColorDrawable(pressed))
        addState(intArrayOf(), ColorDrawable(color))
    }

    /** A square outline (optionally filled). */
    fun outline(context: Context, stroke: Int, fill: Int = Color.TRANSPARENT, width: Int = 2): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = 0f
            setColor(fill)
            setStroke(dp(context, width), stroke)
        }

    /** Remove the platform's ripples, shadows and press animations from a view. */
    fun plain(view: View) {
        view.stateListAnimator = null
        view.elevation = 0f
    }

    /** The small, spaced-out app name above each page's title. */
    fun appName(context: Context) = TextView(context).apply {
        text = "ULTRADISPLAY"
        textSize = 14f
        letterSpacing = 0.12f
        typeface = bold
        setTextColor(Color.WHITE)
    }

    /** A page title: huge, light and lowercase. */
    fun pageTitle(context: Context, title: String) = TextView(context).apply {
        text = title
        textSize = 56f
        typeface = light
        setTextColor(Color.WHITE)
        includeFontPadding = false
        setPadding(0, dp(context, 4), 0, dp(context, 12))
    }

    /** A section heading inside a page. */
    fun heading(context: Context, title: String) = TextView(context).apply {
        text = title
        textSize = 28f
        typeface = light
        setTextColor(Color.WHITE)
        setPadding(0, dp(context, 32), 0, dp(context, 8))
    }

    /** Small gray text. */
    fun hint(context: Context, text: String) = TextView(context).apply {
        this.text = text
        textSize = 14f
        setTextColor(HINT)
        setLineSpacing(0f, 1.15f)
        setPadding(0, dp(context, 6), 0, 0)
    }

    /** A flat button: a white outline that fills white while pressed (or accent-filled when [primary]). */
    fun button(context: Context, label: String, primary: Boolean = false, onClick: () -> Unit) =
        TextView(context).apply {
            text = label
            textSize = 16f
            typeface = regular
            gravity = Gravity.CENTER
            minHeight = dp(context, 48)
            minWidth = dp(context, 120)
            setPadding(dp(context, 20), dp(context, 10), dp(context, 20), dp(context, 10))
            isClickable = true
            isFocusable = true
            background = StateListDrawable().apply {
                val pressed = outline(context, Color.WHITE, Color.WHITE)
                addState(intArrayOf(android.R.attr.state_pressed), pressed)
                addState(intArrayOf(android.R.attr.state_focused), outline(context, Color.WHITE, TILE_PRESSED))
                addState(intArrayOf(-android.R.attr.state_enabled), outline(context, TILE_PRESSED))
                addState(intArrayOf(), if (primary) outline(context, ACCENT, ACCENT) else outline(context, Color.WHITE))
            }
            setTextColor(android.content.res.ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_pressed), intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
                intArrayOf(Color.BLACK, BORDER, Color.WHITE)))
            setOnClickListener { onClick() }
        }

    /** A square text field: a gray outline, white while focused. */
    fun field(context: Context) = EditText(context).apply {
        textSize = 18f
        setHintTextColor(HINT)
        isSingleLine = true
        minHeight = dp(context, 48)
        setPadding(dp(context, 12), dp(context, 8), dp(context, 12), dp(context, 8))
        background = StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), outline(context, Color.WHITE, Color.WHITE))
            addState(intArrayOf(), outline(context, BORDER))
        }
        // Focused fields are white, so their text turns black (as on Windows Phone).
        setTextColor(android.content.res.ColorStateList(
            arrayOf(intArrayOf(android.R.attr.state_focused), intArrayOf()),
            intArrayOf(Color.BLACK, Color.WHITE)))
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            textCursorDrawable = GradientDrawable().apply {
                setColor(ACCENT)
                setSize(dp(context, 2), 0)
            }
        }
        highlightColor = 0x660078D7
    }

    /**
     * A tile: a flat colored rectangle with a small caption at the top and a title (and optional
     * subtitle) at the bottom.
     */
    fun tile(context: Context, caption: String, title: String, subtitle: String?, color: Int, pressed: Int,
             onClick: () -> Unit): Tile = Tile(context, caption, title, subtitle, color, pressed, onClick)

    class Tile(context: Context, caption: String, title: String, subtitle: String?, color: Int, pressed: Int,
               onClick: () -> Unit) : LinearLayout(context) {
        val captionView: TextView
        val titleView: TextView
        val subtitleView: TextView

        init {
            orientation = VERTICAL
            val pad = dp(context, 12)
            setPadding(pad, pad - dp(context, 2), pad, pad)
            background = flat(color, pressed)
            isClickable = true
            isFocusable = true
            setOnClickListener { onClick() }
            captionView = TextView(context).apply {
                text = caption
                textSize = 13f
                setTextColor(0xE6FFFFFF.toInt())
            }
            addView(captionView)
            addView(View(context), LayoutParams(0, 0, 1f)) // pushes the title to the bottom
            titleView = TextView(context).apply {
                text = title
                textSize = 22f
                typeface = light
                setTextColor(Color.WHITE)
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                includeFontPadding = false
            }
            addView(titleView)
            subtitleView = TextView(context).apply {
                textSize = 13f
                setTextColor(0xCCFFFFFF.toInt())
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                setPadding(0, dp(context, 4), 0, 0)
            }
            addView(subtitleView)
            setSubtitle(subtitle)
        }

        fun setSubtitle(text: String?) {
            subtitleView.text = text ?: ""
            subtitleView.visibility = if (text.isNullOrEmpty()) GONE else VISIBLE
        }

        override fun setEnabled(enabled: Boolean) {
            super.setEnabled(enabled)
            alpha = if (enabled) 1f else 0.6f
        }
    }

    /**
     * A row of flat, square options; the selected one is filled with the accent color.
     * Wraps onto more lines on narrow screens.
     */
    fun choices(context: Context, options: List<String>, selected: Int, onSelect: (Int) -> Unit): View {
        val row = FlowLayout(context, dp(context, 8))
        val segments = ArrayList<TextView>()
        fun paint(sel: Int) = segments.forEachIndexed { i, v ->
            v.isSelected = i == sel
        }
        options.forEachIndexed { i, label ->
            val segment = TextView(context).apply {
                text = label
                textSize = 16f
                gravity = Gravity.CENTER
                minHeight = dp(context, 48)
                minWidth = dp(context, 72)
                setPadding(dp(context, 16), dp(context, 8), dp(context, 16), dp(context, 8))
                isClickable = true
                isFocusable = true
                background = StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_selected), ColorDrawable(ACCENT))
                    addState(intArrayOf(android.R.attr.state_pressed), outline(context, Color.WHITE, TILE_PRESSED))
                    addState(intArrayOf(android.R.attr.state_focused), outline(context, Color.WHITE))
                    addState(intArrayOf(), outline(context, BORDER))
                }
                setTextColor(Color.WHITE)
                setOnClickListener {
                    paint(i)
                    onSelect(i)
                }
            }
            segments.add(segment)
            row.addView(segment)
        }
        paint(selected)
        return row
    }

    /** A setting that's on or off: a label with a square Metro toggle switch on the right. */
    fun toggle(context: Context, label: String, on: Boolean, onChange: (Boolean) -> Unit): View {
        val switch = Switch(context).apply { checked = on }
        val state = TextView(context).apply {
            textSize = 16f
            setTextColor(HINT)
            setPadding(dp(context, 12), 0, dp(context, 12), 0)
        }
        fun refresh() { state.text = if (switch.checked) "on" else "off" }
        refresh()
        return LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(context, 56)
            isClickable = true
            isFocusable = true
            background = flat(Color.TRANSPARENT, TILE)
            addView(TextView(context).apply {
                text = label
                textSize = 18f
                setTextColor(Color.WHITE)
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(state)
            addView(switch, LinearLayout.LayoutParams(dp(context, 64), dp(context, 28)))
            setOnClickListener {
                switch.checked = !switch.checked
                refresh()
                onChange(switch.checked)
            }
        }
    }

    /** Windows Phone's toggle: a square outlined track, accent-filled when on, with a solid square thumb. */
    class Switch(context: Context) : View(context) {
        var checked = false
            set(value) { field = value; invalidate() }
        private val paint = Paint()
        private val stroke = dp(context, 2).toFloat()
        private val thumb = dp(context, 14).toFloat()

        override fun onDraw(canvas: Canvas) {
            val w = width.toFloat()
            val h = height.toFloat()
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = stroke
            paint.color = Color.WHITE
            canvas.drawRect(stroke / 2, stroke / 2, w - stroke / 2, h - stroke / 2, paint)
            paint.style = Paint.Style.FILL
            val inset = stroke * 2
            if (checked) {
                paint.color = ACCENT
                canvas.drawRect(inset, inset, w - thumb - inset, h - inset, paint)
            }
            paint.color = Color.WHITE
            val left = if (checked) w - thumb else 0f
            canvas.drawRect(left, 0f, left + thumb, h, paint)
        }
    }

    /** Lays out children left to right, wrapping onto new lines, with [gap] between them. */
    class FlowLayout(context: Context, private val gap: Int) : ViewGroup(context) {
        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val maxWidth = MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight
            var x = 0
            var y = 0
            var lineHeight = 0
            var widest = 0
            for (i in 0 until childCount) {
                val child = getChildAt(i)
                if (child.visibility == GONE) continue
                child.measure(MeasureSpec.makeMeasureSpec(maxWidth, MeasureSpec.AT_MOST),
                    MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
                if (x > 0 && x + child.measuredWidth > maxWidth) {
                    x = 0
                    y += lineHeight + gap
                    lineHeight = 0
                }
                x += child.measuredWidth + gap
                widest = maxOf(widest, x - gap)
                lineHeight = maxOf(lineHeight, child.measuredHeight)
            }
            val width = if (MeasureSpec.getMode(widthMeasureSpec) == MeasureSpec.EXACTLY)
                MeasureSpec.getSize(widthMeasureSpec) else widest + paddingLeft + paddingRight
            setMeasuredDimension(width, y + lineHeight + paddingTop + paddingBottom)
        }

        override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
            val maxWidth = r - l - paddingLeft - paddingRight
            var x = 0
            var y = 0
            var lineHeight = 0
            for (i in 0 until childCount) {
                val child = getChildAt(i)
                if (child.visibility == GONE) continue
                if (x > 0 && x + child.measuredWidth > maxWidth) {
                    x = 0
                    y += lineHeight + gap
                    lineHeight = 0
                }
                child.layout(paddingLeft + x, paddingTop + y,
                    paddingLeft + x + child.measuredWidth, paddingTop + y + child.measuredHeight)
                x += child.measuredWidth + gap
                lineHeight = maxOf(lineHeight, child.measuredHeight)
            }
        }
    }

    /** Equal-sized tiles in as many columns as fit (at least 2), like a Start screen. */
    class TileGrid(context: Context) : ViewGroup(context) {
        private val gap = dp(context, 8)
        private val minTile = dp(context, 180)
        private val tileHeight = dp(context, 150)
        private var columns = 2

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val width = MeasureSpec.getSize(widthMeasureSpec)
            columns = ((width + gap) / (minTile + gap)).coerceIn(2, 4)
            val tileWidth = (width - gap * (columns - 1)) / columns
            var count = 0
            for (i in 0 until childCount) {
                val child = getChildAt(i)
                if (child.visibility == GONE) continue
                child.measure(MeasureSpec.makeMeasureSpec(tileWidth, MeasureSpec.EXACTLY),
                    MeasureSpec.makeMeasureSpec(tileHeight, MeasureSpec.EXACTLY))
                count++
            }
            val rows = (count + columns - 1) / columns
            setMeasuredDimension(width, if (rows == 0) 0 else rows * tileHeight + (rows - 1) * gap)
        }

        override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
            var n = 0
            for (i in 0 until childCount) {
                val child = getChildAt(i)
                if (child.visibility == GONE) continue
                val x = (n % columns) * (child.measuredWidth + gap)
                val y = (n / columns) * (tileHeight + gap)
                child.layout(x, y, x + child.measuredWidth, y + child.measuredHeight)
                n++
            }
        }
    }

    /** Keep [view]'s content clear of the status bar, navigation bar and on-screen keyboard. */
    fun fitInsets(activity: Activity, view: View) {
        activity.window.statusBarColor = Color.BLACK
        activity.window.navigationBarColor = Color.BLACK
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            view.setOnApplyWindowInsetsListener { v, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()
                    or WindowInsets.Type.ime())
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        } else {
            view.fitsSystemWindows = true
        }
    }
}
