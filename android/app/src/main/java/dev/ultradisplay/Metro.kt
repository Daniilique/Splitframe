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
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Build
import android.text.SpannableString
import android.text.Spanned
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The app's look: Metro meets a noir graphic novel. From Metro: flat square tiles, big type, one
 * accent color and no rounded corners (every background here is a plain rectangle). From the noir
 * comic: stark black and white, blood red as the accent, heavy condensed uppercase titles and hard
 * red bars and slashes.
 *
 * Two palettes: dark (the default) and light ("paper"). Call [applyTheme] first in each screen's
 * onCreate; the colors below then follow the chosen theme. The stream screen is always dark.
 */
object Metro {
    const val ACCENT = 0xFFD7182A.toInt()          // blood red
    const val ACCENT_PRESSED = 0xFFFF3B4E.toInt()

    const val THEME_DARK = "dark"
    const val THEME_LIGHT = "light"

    var dark = true; private set
    /** Page background. */
    var BG = Color.BLACK; private set
    /** Text and lines on [BG]. */
    var INK = Color.WHITE; private set
    /** Neutral tiles (their text is always white). */
    var TILE = 0xFF161616.toInt(); private set
    var TILE_PRESSED = 0xFF2E2E2E.toInt(); private set
    /** Pressed or focused rows and options on [BG]. */
    var SURFACE_PRESSED = 0xFF1E1E1E.toInt(); private set
    /** Unselected outlines. */
    var BORDER = 0xFF6A6A6A.toInt(); private set
    /** Secondary text. */
    var HINT = 0xFF9C9C9C.toInt(); private set

    val light: Typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
    val regular: Typeface = Typeface.create("sans-serif", Typeface.NORMAL)
    val bold: Typeface = Typeface.create("sans-serif", Typeface.BOLD)
    /** Heavy condensed type for page titles and labels. */
    val heavy: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)

    fun dp(context: Context, v: Int) = (v * context.resources.displayMetrics.density).toInt()

    fun theme(context: Context): String =
        context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
            .getString(SettingsActivity.KEY_THEME, THEME_DARK) ?: THEME_DARK

    /** Picks the palette from the settings and paints the window and system bars to match. */
    fun applyTheme(activity: Activity) {
        dark = theme(activity) != THEME_LIGHT
        if (dark) {
            BG = Color.BLACK; INK = Color.WHITE
            TILE = 0xFF161616.toInt(); TILE_PRESSED = 0xFF2E2E2E.toInt()
            SURFACE_PRESSED = 0xFF1E1E1E.toInt(); BORDER = 0xFF6A6A6A.toInt(); HINT = 0xFF9C9C9C.toInt()
        } else {
            BG = 0xFFEFEBE2.toInt(); INK = 0xFF0A0A0A.toInt()     // off-white paper, black ink
            TILE = 0xFF0A0A0A.toInt(); TILE_PRESSED = 0xFF2A2A2A.toInt()
            SURFACE_PRESSED = 0xFFDAD4C8.toInt(); BORDER = 0xFF8A857C.toInt(); HINT = 0xFF5E5A53.toInt()
        }
        activity.window.decorView // creates the window's views: insetsController is null before that
        activity.window.setBackgroundDrawable(ColorDrawable(BG))
        activity.window.statusBarColor = BG
        activity.window.navigationBarColor = BG
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val lightBars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            activity.window.insetsController?.setSystemBarsAppearance(if (dark) 0 else lightBars, lightBars)
        } else {
            @Suppress("DEPRECATION")
            activity.window.decorView.systemUiVisibility = if (dark) 0 else
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        }
    }

    /** A flat fill that changes color while pressed or focused. */
    fun flat(color: Int, pressed: Int): Drawable = StateListDrawable().apply {
        addState(intArrayOf(android.R.attr.state_pressed), ColorDrawable(pressed))
        addState(intArrayOf(android.R.attr.state_focused), ColorDrawable(pressed))
        addState(intArrayOf(), ColorDrawable(color))
    }

    /** A flat fill with a hard red bar down its left edge. */
    fun striped(context: Context, color: Int): Drawable =
        LayerDrawable(arrayOf(ColorDrawable(color), ColorDrawable(ACCENT))).apply {
            setLayerGravity(1, Gravity.START or Gravity.FILL_VERTICAL)
            setLayerWidth(1, dp(context, 6))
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

    /** The app's name above each page's title: a red block, then the name, spaced out. */
    fun appName(context: Context): View = LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        addView(View(context).apply { setBackgroundColor(ACCENT) },
            LinearLayout.LayoutParams(dp(context, 12), dp(context, 12)).apply { marginEnd = dp(context, 10) })
        addView(TextView(context).apply {
            text = "ULTRADISPLAY"
            textSize = 14f
            letterSpacing = 0.3f
            typeface = Metro.heavy
            setTextColor(INK)
        })
    }

    /** A page title: huge, heavy, condensed and uppercase, over a hard red bar. */
    fun pageTitle(context: Context, title: String): View = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(0, dp(context, 8), 0, dp(context, 20))
        addView(TextView(context).apply {
            text = title.uppercase()
            textSize = 64f
            typeface = Metro.heavy
            letterSpacing = -0.02f
            setTextColor(INK)
            includeFontPadding = false
        })
        addView(View(context).apply { setBackgroundColor(ACCENT) },
            LinearLayout.LayoutParams(dp(context, 120), dp(context, 8)).apply { topMargin = dp(context, 8) })
    }

    /** A section heading inside a page: Metro's light lowercase, behind a red slash. */
    fun heading(context: Context, title: String) = TextView(context).apply {
        text = SpannableString("/ $title").apply {
            setSpan(ForegroundColorSpan(ACCENT), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        textSize = 28f
        typeface = light
        setTextColor(INK)
        setPadding(0, dp(context, 32), 0, dp(context, 8))
    }

    /** Small secondary text. */
    fun hint(context: Context, text: String) = TextView(context).apply {
        this.text = text
        textSize = 14f
        setTextColor(HINT)
        setLineSpacing(0f, 1.15f)
        setPadding(0, dp(context, 6), 0, 0)
    }

    /** A flat button: an ink outline that fills with ink while pressed (or red when [primary]). */
    fun button(context: Context, label: String, primary: Boolean = false, onClick: () -> Unit) =
        TextView(context).apply {
            text = label.uppercase()
            textSize = 16f
            typeface = Metro.heavy
            letterSpacing = 0.12f
            gravity = Gravity.CENTER
            minHeight = dp(context, 48)
            minWidth = dp(context, 120)
            setPadding(dp(context, 20), dp(context, 10), dp(context, 20), dp(context, 10))
            isClickable = true
            isFocusable = true
            background = StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), outline(context, INK, INK))
                addState(intArrayOf(android.R.attr.state_focused), outline(context, INK, SURFACE_PRESSED))
                addState(intArrayOf(-android.R.attr.state_enabled), outline(context, BORDER))
                addState(intArrayOf(), if (primary) outline(context, ACCENT, ACCENT) else outline(context, INK))
            }
            setTextColor(android.content.res.ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_pressed), intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
                intArrayOf(BG, BORDER, if (primary) Color.WHITE else INK)))
            setOnClickListener { onClick() }
        }

    /** A square text field: an outline; while focused it's filled with ink and the text inverts. */
    fun field(context: Context) = EditText(context).apply {
        textSize = 18f
        setHintTextColor(HINT)
        isSingleLine = true
        minHeight = dp(context, 48)
        setPadding(dp(context, 12), dp(context, 8), dp(context, 12), dp(context, 8))
        background = StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), outline(context, INK, INK))
            addState(intArrayOf(), outline(context, BORDER))
        }
        setTextColor(android.content.res.ColorStateList(
            arrayOf(intArrayOf(android.R.attr.state_focused), intArrayOf()),
            intArrayOf(BG, INK)))
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            textCursorDrawable = GradientDrawable().apply {
                setColor(ACCENT)
                setSize(dp(context, 2), 0)
            }
        }
        highlightColor = 0x66D7182A
    }

    /**
     * A tile: a flat rectangle with a small uppercase caption at the top and a title (and optional
     * subtitle) at the bottom. Neutral tiles ([color] isn't [ACCENT]) get a red bar down their left edge.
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
            val pad = dp(context, 14)
            val stripe = color != ACCENT
            setPadding(pad + if (stripe) dp(context, 6) else 0, pad - dp(context, 2), pad, pad)
            background = if (stripe) StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), striped(context, pressed))
                addState(intArrayOf(android.R.attr.state_focused), striped(context, pressed))
                addState(intArrayOf(), striped(context, color))
            } else flat(color, pressed)
            isClickable = true
            isFocusable = true
            setOnClickListener { onClick() }
            captionView = TextView(context).apply {
                text = caption.uppercase()
                textSize = 12f
                typeface = Metro.heavy
                letterSpacing = 0.2f
                setTextColor(0xE6FFFFFF.toInt())
            }
            addView(captionView)
            addView(View(context), LayoutParams(0, 0, 1f)) // pushes the title to the bottom
            titleView = TextView(context).apply {
                text = title
                textSize = 24f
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
     * A row of flat, square options; the selected one is filled red.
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
                    addState(intArrayOf(android.R.attr.state_pressed), outline(context, INK, SURFACE_PRESSED))
                    addState(intArrayOf(android.R.attr.state_focused), outline(context, INK))
                    addState(intArrayOf(), outline(context, BORDER))
                }
                setTextColor(android.content.res.ColorStateList(
                    arrayOf(intArrayOf(android.R.attr.state_selected), intArrayOf()),
                    intArrayOf(Color.WHITE, INK)))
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

    /** A setting that's on or off: a label with a square toggle switch on the right. */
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
            background = flat(Color.TRANSPARENT, SURFACE_PRESSED)
            addView(TextView(context).apply {
                text = label
                textSize = 18f
                setTextColor(INK)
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

    /** Windows Phone's toggle: a square outlined track, red-filled when on, with a solid square thumb. */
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
            paint.color = INK
            canvas.drawRect(stroke / 2, stroke / 2, w - stroke / 2, h - stroke / 2, paint)
            paint.style = Paint.Style.FILL
            val inset = stroke * 2
            if (checked) {
                paint.color = ACCENT
                canvas.drawRect(inset, inset, w - thumb - inset, h - inset, paint)
            }
            paint.color = INK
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
