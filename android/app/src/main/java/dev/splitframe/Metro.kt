package dev.splitframe

import android.animation.ArgbEvaluator
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.Activity
import android.app.Dialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Build
import android.text.TextUtils
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.Window
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.accessibility.AccessibilityNodeInfo
import android.view.animation.PathInterpolator
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * The app's look, "refined noir": near-black (or warm paper) pages, rounded cards, and blood red used
 * sparingly, for the one main action on a screen and for what's selected or on.
 *
 * Two palettes: dark (the default) and light. Call [applyTheme] first in each screen's onCreate; the
 * colors below then follow the chosen theme. The stream screen is always dark.
 */
object Metro {
    const val ACCENT = 0xFFD7182A.toInt()          // blood red; white text on it passes contrast
    const val ACCENT_PRESSED = 0xFFB01423.toInt()

    const val THEME_DARK = "dark"
    const val THEME_LIGHT = "light"

    var dark = true; private set
    /** Page background. */
    var BG = 0xFF0E0E10.toInt(); private set
    /** Cards. */
    var SURFACE = 0xFF18181B.toInt(); private set
    /** Inside cards: icon boxes, the segmented control's track, text fields. */
    var SURFACE_2 = 0xFF232328.toInt(); private set
    /** Pressed or focused rows and buttons. */
    var SURFACE_PRESSED = 0xFF2A2A30.toInt(); private set
    /** Card outlines and dividers. */
    var LINE = 0xFF26262B.toInt(); private set
    /** Main text. */
    var INK = 0xFFF4F4F5.toInt(); private set
    /** Unselected options. */
    var INK_SOFT = 0xFFD4D4D8.toInt(); private set
    /** Secondary text. */
    var HINT = 0xFFA1A1AA.toInt(); private set
    /** Text buttons and links: the accent, lightened enough to read on the page. */
    var LINK = 0xFFFF6B6B.toInt(); private set
    /** The "paired" dot. */
    var OK = 0xFF34D399.toInt(); private set
    /** A switch that's off: track and thumb. */
    var SWITCH_OFF = 0xFF3F3F46.toInt(); private set
    var THUMB_OFF = 0xFFD4D4D8.toInt(); private set

    /** The app's font at three weights, for texts, labels and titles. [loadFonts] sets them for the screen's language. */
    var regular: Typeface = Typeface.create("sans-serif", Typeface.NORMAL); private set
    var medium: Typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL); private set
    var bold: Typeface = Typeface.create("sans-serif", Typeface.BOLD); private set

    private val brandFaces = HashMap<Int, Typeface>()

    /**
     * Public Sans at [weight] (100 to 900), in every language: for the app's name, addresses and codes. It's one
     * variable font in the app's assets (SIL Open Font License, assets/fonts/OFL.txt). Falls back to the system
     * font if it can't load.
     */
    fun brand(context: Context, weight: Int): Typeface = brandFaces.getOrPut(weight) {
        try {
            Typeface.Builder(context.assets, "fonts/PublicSans.ttf")
                .setFontVariationSettings("'wght' $weight")
                .setWeight(weight)
                .build() ?: system(weight)
        } catch (e: RuntimeException) {
            system(weight)
        }
    }

    /**
     * Picks the font of all other texts: [brand], or the system font in the languages that need letters Public Sans
     * doesn't have, so that a Latin word in a sentence doesn't look different from the words around it.
     * Call it before making a screen's views; [applyTheme] does.
     */
    fun loadFonts(context: Context) {
        val missing = context.resources.configuration.locales[0].language in setOf("uk", "ru", "ja")
        fun face(weight: Int) = if (missing) system(weight) else brand(context, weight)
        regular = face(400)
        medium = face(500)
        bold = face(700)
    }

    private fun system(weight: Int): Typeface = when {
        weight >= 600 -> Typeface.create("sans-serif", Typeface.BOLD)
        weight >= 500 -> Typeface.create("sans-serif-medium", Typeface.NORMAL)
        else -> Typeface.create("sans-serif", Typeface.NORMAL)
    }

    fun dp(context: Context, v: Int) = (v * context.resources.displayMetrics.density).toInt()

    fun theme(context: Context): String =
        context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
            .getString(SettingsActivity.KEY_THEME, THEME_DARK) ?: THEME_DARK

    /** Loads the fonts, picks the palette from the settings and paints the window and system bars to match. */
    fun applyTheme(activity: Activity) {
        loadFonts(activity)
        dark = theme(activity) != THEME_LIGHT
        if (dark) {
            BG = 0xFF0E0E10.toInt(); SURFACE = 0xFF18181B.toInt(); SURFACE_2 = 0xFF232328.toInt()
            SURFACE_PRESSED = 0xFF2A2A30.toInt(); LINE = 0xFF26262B.toInt()
            INK = 0xFFF4F4F5.toInt(); INK_SOFT = 0xFFD4D4D8.toInt(); HINT = 0xFFA1A1AA.toInt()
            LINK = 0xFFFF6B6B.toInt(); OK = 0xFF34D399.toInt()
            SWITCH_OFF = 0xFF3F3F46.toInt(); THUMB_OFF = 0xFFD4D4D8.toInt()
        } else {
            BG = 0xFFF4F2EE.toInt(); SURFACE = Color.WHITE; SURFACE_2 = 0xFFEFECE6.toInt()
            SURFACE_PRESSED = 0xFFE6E2DA.toInt(); LINE = 0xFFE3DFD8.toInt()
            INK = 0xFF18181B.toInt(); INK_SOFT = 0xFF3F3F46.toInt(); HINT = 0xFF5E5A53.toInt()
            LINK = 0xFFB0101F.toInt(); OK = 0xFF15803D.toInt()
            SWITCH_OFF = 0xFFD6D2CA.toInt(); THUMB_OFF = Color.WHITE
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

    // --- Shapes

    /** A rounded rectangle, optionally outlined (dashed when [dash] > 0). */
    fun rounded(context: Context, color: Int, radiusDp: Int, strokeColor: Int = 0, dash: Int = 0): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(context, radiusDp).toFloat()
            setColor(color)
            if (strokeColor != 0) {
                if (dash > 0) setStroke(dp(context, 1), strokeColor, dp(context, dash).toFloat(), dp(context, dash).toFloat())
                else setStroke(dp(context, 1), strokeColor)
            }
        }

    /** A fill that changes color while pressed or focused (keyboard and remote focus). */
    fun pressable(context: Context, color: Int, pressed: Int, radiusDp: Int = 0): Drawable = StateListDrawable().apply {
        addState(intArrayOf(android.R.attr.state_pressed), rounded(context, pressed, radiusDp))
        addState(intArrayOf(android.R.attr.state_focused), rounded(context, pressed, radiusDp))
        addState(intArrayOf(), rounded(context, color, radiusDp))
    }

    /** Remove the platform's ripples, shadows and press animations from a view. */
    fun plain(view: View) {
        view.stateListAnimator = null
        view.elevation = 0f
    }

    // --- Text

    fun text(context: Context, text: String, sizeSp: Float, color: Int = INK, face: Typeface = regular) =
        TextView(context).apply {
            this.text = text
            textSize = sizeSp
            setTextColor(color)
            typeface = face
        }

    /** Small secondary text. */
    fun hint(context: Context, text: String) = TextView(context).apply {
        this.text = text
        textSize = 13f
        typeface = regular
        setTextColor(HINT)
        setLineSpacing(0f, 1.15f)
    }

    /** A screen's title, with an optional line under it. */
    fun pageTitle(context: Context, title: String, subtitle: String? = null): View = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(0, dp(context, 24), 0, 0)
        addView(text(context, title, if (large(context)) 40f else 34f, INK, bold).apply { includeFontPadding = false })
        if (subtitle != null) addView(text(context, subtitle, 15f, HINT).apply {
            setLineSpacing(0f, 1.15f)
            setPadding(0, dp(context, 8), 0, 0)
        })
    }

    /** A small spaced-out label above a card, with an optional action (a text button) on the right. */
    fun sectionLabel(context: Context, label: String, action: View? = null): View = LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(context, 44)
        setPadding(0, dp(context, 20), 0, dp(context, 4))
        addView(text(context, label.uppercase(), 12f, HINT, medium).apply { letterSpacing = 0.12f },
            LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (action != null) addView(action)
    }

    // --- Icons

    fun icon(context: Context, res: Int, color: Int, sizeDp: Int = 22): ImageView = ImageView(context).apply {
        setImageResource(res)
        imageTintList = ColorStateList.valueOf(color)
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        layoutParams = LinearLayout.LayoutParams(dp(context, sizeDp), dp(context, sizeDp))
    }

    /** A square icon button on a card-colored background, e.g. Settings. */
    fun iconButton(context: Context, res: Int, description: String, onClick: () -> Unit): ImageView =
        ImageView(context).apply {
            setImageResource(res)
            imageTintList = ColorStateList.valueOf(INK)
            scaleType = ImageView.ScaleType.CENTER
            contentDescription = description
            background = pressable(context, SURFACE, SURFACE_PRESSED, 12)
            isClickable = true
            isFocusable = true
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(dp(context, 44), dp(context, 44))
        }

    /** An icon in a rounded box, leading a card. */
    fun iconBox(context: Context, res: Int): View = LinearLayout(context).apply {
        gravity = Gravity.CENTER
        background = rounded(context, SURFACE_2, 12)
        addView(icon(context, res, INK, 24))
        layoutParams = LinearLayout.LayoutParams(dp(context, 48), dp(context, 48))
    }

    /** A small round dot, e.g. green for a paired PC. */
    fun dot(context: Context, color: Int): View = View(context).apply {
        background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(color) }
        layoutParams = LinearLayout.LayoutParams(dp(context, 7), dp(context, 7)).apply { marginEnd = dp(context, 6) }
    }

    // --- Bars

    /** The connect screen's top bar: the app's logo and name, and a settings button. */
    fun appBar(context: Context, onSettings: () -> Unit): View = LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(context, 48)
        addView(ImageView(context).apply { setImageResource(R.drawable.ic_logo) },
            LinearLayout.LayoutParams(dp(context, 32), dp(context, 32)).apply { marginEnd = dp(context, 10) })
        addView(text(context, "Splitframe", 17f, INK, brand(context, 600)).apply { letterSpacing = 0.02f },
            LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        addView(iconButton(context, R.drawable.ic_settings, context.getString(R.string.settings), onSettings))
    }

    /** A sub-screen's top bar: back, then the title. */
    fun backBar(activity: Activity, title: String): View = LinearLayout(activity).apply {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(activity, 48)
        addView(ImageView(activity).apply {
            setImageResource(R.drawable.ic_back)
            imageTintList = ColorStateList.valueOf(INK)
            scaleType = ImageView.ScaleType.CENTER
            contentDescription = context.getString(R.string.back)
            background = pressable(activity, Color.TRANSPARENT, SURFACE_PRESSED, 22)
            isClickable = true
            isFocusable = true
            setOnClickListener { activity.finish() }
        }, LinearLayout.LayoutParams(dp(activity, 44), dp(activity, 44)).apply {
            marginStart = -dp(activity, 10)
            marginEnd = dp(activity, 4)
        })
        addView(text(activity, title, 24f, INK, bold))
    }

    // --- Cards and rows

    /** A rounded card. Rows added to it reach its edges; [group] adds dividers between them. */
    fun card(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = rounded(context, SURFACE, 18, LINE)
        clipToOutline = true // pressed rows keep the rounded corners
    }

    /** A card holding [rows], with a thin line between each. */
    fun group(context: Context, rows: List<View>): LinearLayout = card(context).apply {
        rows.forEachIndexed { i, row ->
            if (i > 0) addView(View(context).apply { setBackgroundColor(LINE) },
                LinearLayout.LayoutParams(MATCH_PARENT, 1).apply { marginStart = dp(context, 16) })
            addView(row, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
    }

    /**
     * A row in a card: an optional icon, a title (and subtitle), and an optional view on the right.
     * Clickable when [onClick] is given.
     */
    fun row(context: Context, title: String, subtitle: String? = null, iconRes: Int = 0, trailing: View? = null,
            onClick: (() -> Unit)? = null): LinearLayout = LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(context, 52)
        setPadding(dp(context, 16), dp(context, 10), dp(context, 16), dp(context, 10))
        if (iconRes != 0) addView(icon(context, iconRes, INK).apply {
            (layoutParams as LinearLayout.LayoutParams).marginEnd = dp(context, 14)
        })
        addView(LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(text(context, title, 15f, INK, medium))
            if (subtitle != null) addView(text(context, subtitle, 13f, HINT).apply { setPadding(0, dp(context, 2), 0, 0) })
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (trailing != null) addView(trailing)
        if (onClick != null) {
            background = pressable(context, Color.TRANSPARENT, SURFACE_PRESSED)
            isClickable = true
            isFocusable = true
            setOnClickListener { onClick() }
        }
    }

    /** A row that shows a setting's value and opens a list of choices. */
    fun valueRow(context: Context, title: String, value: String, onClick: () -> Unit): Pair<LinearLayout, TextView> {
        val valueView = text(context, value, 15f, HINT).apply {
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        val trailing = LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(valueView)
            addView(icon(context, R.drawable.ic_chevron, HINT, 18).apply {
                (layoutParams as LinearLayout.LayoutParams).marginStart = dp(context, 4)
            })
        }
        return row(context, title, trailing = trailing, onClick = onClick) to valueView
    }

    /** A setting that's on or off: a row with a switch on the right. The whole row toggles it. */
    fun switchRow(context: Context, title: String, subtitle: String?, on: Boolean, onChange: (Boolean) -> Unit): View {
        val switch = Switch(context).apply {
            checked = on
            layoutParams = LinearLayout.LayoutParams(dp(context, 46), dp(context, 28)).apply { marginStart = dp(context, 12) }
        }
        return row(context, title, subtitle, trailing = switch) {
            switch.checked = !switch.checked
            onChange(switch.checked)
        }.apply {
            // Read out as a switch, with its state, by TalkBack.
            accessibilityDelegate = object : View.AccessibilityDelegate() {
                override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                    super.onInitializeAccessibilityNodeInfo(host, info)
                    info.className = android.widget.Switch::class.java.name
                    info.isCheckable = true
                    info.isChecked = switch.checked
                }
            }
        }
    }

    /** A rounded switch: red track and white thumb when on. The thumb slides over when it's switched. */
    class Switch(context: Context) : View(context) {
        var checked = false
            set(value) {
                field = value
                slide.to(if (value) 1f else 0f, animate = isLaidOut)
            }
        private val slide = Slide(0f) { invalidate() }
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val rect = RectF()
        private val inset = dp(context, 3).toFloat()

        init { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO } // the row speaks for it

        override fun onDraw(canvas: Canvas) {
            val w = width.toFloat()
            val h = height.toFloat()
            val on = slide.at
            paint.color = blend(SWITCH_OFF, ACCENT, on)
            rect.set(0f, 0f, w, h)
            canvas.drawRoundRect(rect, h / 2, h / 2, paint)
            val r = h / 2 - inset
            paint.color = blend(THUMB_OFF, Color.WHITE, on)
            canvas.drawCircle(inset + r + (w - 2 * (inset + r)) * on, h / 2, r, paint)
        }
    }

    /** A number that glides to its next value, calling [onMove] on the way. Jumps if the device has animations off. */
    private class Slide(start: Float, private val onMove: () -> Unit) {
        var at = start; private set
        private var animator: ValueAnimator? = null

        fun to(target: Float, animate: Boolean = true) {
            animator?.cancel()
            animator = null
            if (!animate || at == target) {
                at = target
                onMove()
                return
            }
            animator = ValueAnimator.ofFloat(at, target).apply {
                duration = 260
                interpolator = PathInterpolator(0.2f, 0f, 0f, 1f) // quick to start, soft to stop
                addUpdateListener {
                    at = it.animatedValue as Float
                    onMove()
                }
                start()
            }
        }
    }

    /** The color [part] of the way (0 to 1) from one color to another. */
    private fun blend(from: Int, to: Int, part: Float): Int =
        ArgbEvaluator().evaluate(part.coerceIn(0f, 1f), from, to) as Int

    /**
     * A segmented control: options side by side on a track; the selected one is filled red.
     * [weights] give options more room (e.g. "Auto" next to short numbers).
     */
    fun segmented(context: Context, options: List<String>, selected: Int, weights: List<Float>? = null,
                  onSelect: (Int) -> Unit): View = Segmented(context, options, selected, weights, onSelect)

    /** The red fill slides to the option that's tapped, and can be dragged along the track. */
    private class Segmented(context: Context, options: List<String>, private var selected: Int, weights: List<Float>?,
                            private val onSelect: (Int) -> Unit) : LinearLayout(context) {
        private val slide = Slide(selected.toFloat()) { moved() } // where the fill is: 1.5 is between options 1 and 2
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ACCENT }
        private val radius = dp(context, 8).toFloat()
        private val slop = ViewConfiguration.get(context).scaledTouchSlop
        private var downX = 0f
        private var downY = 0f
        private var grab = 0f // from the finger to the middle of the fill
        private var held = false // the finger came down on the fill
        private var dragging = false

        init {
            background = rounded(context, SURFACE_2, 10)
            val p = dp(context, 3)
            setPadding(p, p, p, p)
            options.forEachIndexed { i, label ->
                addView(TextView(context).apply {
                    text = label
                    textSize = 14f
                    gravity = Gravity.CENTER
                    maxLines = 1
                    ellipsize = TextUtils.TruncateAt.END
                    setPadding(dp(context, 6), 0, dp(context, 6), 0)
                    isClickable = true
                    isFocusable = true
                    background = StateListDrawable().apply {
                        addState(intArrayOf(android.R.attr.state_selected), ColorDrawable(Color.TRANSPARENT)) // the fill is under it
                        addState(intArrayOf(android.R.attr.state_pressed), rounded(context, SURFACE_PRESSED, 8))
                        addState(intArrayOf(android.R.attr.state_focused), rounded(context, SURFACE_PRESSED, 8))
                        addState(intArrayOf(), ColorDrawable(Color.TRANSPARENT))
                    }
                    setOnClickListener { select(i) }
                }, LayoutParams(0, dp(context, 38), weights?.getOrNull(i) ?: 1f).apply {
                    if (i > 0) marginStart = dp(context, 3)
                })
            }
            mark()
            moved()
        }

        private fun segment(i: Int) = getChildAt(i) as TextView

        private fun middle(i: Int) = segment(i).let { (it.left + it.right) / 2f }

        private fun select(i: Int) {
            slide.to(i.toFloat())
            if (i == selected) return
            selected = i
            mark()
            onSelect(i)
        }

        private fun mark() {
            for (i in 0 until childCount) segment(i).apply {
                isSelected = i == selected
                typeface = if (i == selected) medium else regular
            }
        }

        /** Repaints the fill, and turns the labels white as it passes under them. */
        private fun moved() {
            for (i in 0 until childCount) segment(i).setTextColor(blend(INK_SOFT, Color.WHITE, 1 - abs(slide.at - i)))
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            val i = slide.at.toInt().coerceIn(0, childCount - 1)
            val a = segment(i)
            val b = segment(minOf(i + 1, childCount - 1))
            val part = slide.at - i
            canvas.drawRoundRect(a.left + (b.left - a.left) * part, a.top.toFloat(),
                a.right + (b.right - a.right) * part, a.bottom.toFloat(), radius, radius, paint)
        }

        /** The place, as in [slide], where the middle of the fill is at [x]. */
        private fun placeAt(x: Float): Float {
            for (i in 0 until childCount - 1) {
                val part = (x - middle(i)) / (middle(i + 1) - middle(i))
                if (part <= 1) return i + maxOf(part, 0f)
            }
            return childCount - 1f
        }

        override fun onInterceptTouchEvent(event: MotionEvent): Boolean {
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.x
                    downY = event.y
                    grab = middle(selected) - event.x
                    held = abs(grab) <= segment(selected).width / 2f
                    dragging = false
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = abs(event.x - downX)
                    if (held && dx > slop && dx > abs(event.y - downY)) {
                        dragging = true
                        grab += downX - event.x // starts from where the fill is, without a jump
                        parent.requestDisallowInterceptTouchEvent(true) // the page doesn't scroll meanwhile
                    }
                }
            }
            return dragging
        }

        @SuppressLint("ClickableViewAccessibility") // only dragging; the options themselves are what's clicked
        override fun onTouchEvent(event: MotionEvent): Boolean {
            if (!dragging) return false
            when (event.actionMasked) {
                MotionEvent.ACTION_MOVE -> slide.to(placeAt(event.x + grab), animate = false)
                MotionEvent.ACTION_UP -> {
                    dragging = false
                    select(slide.at.roundToInt())
                }
                MotionEvent.ACTION_CANCEL -> {
                    dragging = false
                    slide.to(selected.toFloat())
                }
            }
            return true
        }
    }

    /** A setting inside a card that isn't a single row: a label, then [content], then an optional hint. */
    fun block(context: Context, label: String, content: View, hint: String? = null): View = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(context, 16), dp(context, 14), dp(context, 16), dp(context, 14))
        addView(text(context, label, 15f, INK, medium))
        addView(content, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(context, 10) })
        if (hint != null) addView(hint(context, hint).apply { setPadding(0, dp(context, 8), 0, 0) })
    }

    // --- Buttons and fields

    /** The main action: a red, rounded, full-width button. */
    fun primaryButton(context: Context, label: String, onClick: () -> Unit) = TextView(context).apply {
        text = label
        textSize = 16f
        typeface = medium
        gravity = Gravity.CENTER
        setTextColor(Color.WHITE)
        minHeight = dp(context, 50)
        setPadding(dp(context, 20), dp(context, 8), dp(context, 20), dp(context, 8))
        background = pressable(context, ACCENT, ACCENT_PRESSED, 12)
        isClickable = true
        isFocusable = true
        setOnClickListener { onClick() }
    }

    /** A full-width button that isn't the main action: a grey box, with a second line under the label. */
    fun secondaryButton(context: Context, label: String, detail: String, onClick: () -> Unit): View = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        minimumHeight = dp(context, 60)
        setPadding(dp(context, 20), dp(context, 10), dp(context, 20), dp(context, 10))
        background = pressable(context, SURFACE_2, SURFACE_PRESSED, 12)
        addView(text(context, label, 16f, INK, medium).apply { gravity = Gravity.CENTER })
        addView(text(context, detail, 14f, LINK).apply { gravity = Gravity.CENTER })
        isClickable = true
        isFocusable = true
        setOnClickListener { onClick() }
    }

    /** A quiet action: red text, no box. */
    fun textButton(context: Context, label: String, onClick: () -> Unit) = TextView(context).apply {
        text = label
        textSize = 14f
        typeface = medium
        gravity = Gravity.CENTER
        setTextColor(ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()), intArrayOf(HINT, LINK)))
        minHeight = dp(context, 44)
        setPadding(dp(context, 12), 0, dp(context, 12), 0)
        background = pressable(context, Color.TRANSPARENT, SURFACE_PRESSED, 10)
        isClickable = true
        isFocusable = true
        setOnClickListener { onClick() }
    }

    /** A rounded text field; outlined in red while focused. */
    fun field(context: Context) = EditText(context).apply {
        textSize = 16f
        typeface = regular
        setTextColor(INK)
        setHintTextColor(HINT)
        isSingleLine = true
        minHeight = dp(context, 48)
        setPadding(dp(context, 14), dp(context, 8), dp(context, 14), dp(context, 8))
        background = StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), rounded(context, SURFACE_2, 12).apply {
                setStroke(dp(context, 2), ACCENT)
            })
            addState(intArrayOf(), rounded(context, SURFACE_2, 12))
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            textCursorDrawable = GradientDrawable().apply {
                setColor(ACCENT)
                setSize(dp(context, 2), 0)
            }
        }
        highlightColor = 0x66D7182A
    }

    // --- Dialogs

    /** A rounded dialog box holding [content], sized for phones and tablets. */
    private fun showBox(activity: Activity, content: (Dialog) -> View) {
        val dialog = Dialog(activity)
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE)
        // Scrolls when it's taller than the screen, such as the languages on a phone held sideways.
        dialog.setContentView(android.widget.ScrollView(activity).apply { addView(content(dialog)) })
        dialog.window?.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        // Closed with its screen (turning it, a theme change), or Android complains of a leaked window.
        val app = activity.application
        val closer = object : android.app.Application.ActivityLifecycleCallbacks {
            override fun onActivityDestroyed(a: Activity) { if (a === activity) dialog.dismiss() }
            override fun onActivityCreated(a: Activity, state: android.os.Bundle?) {}
            override fun onActivityStarted(a: Activity) {}
            override fun onActivityResumed(a: Activity) {}
            override fun onActivityPaused(a: Activity) {}
            override fun onActivityStopped(a: Activity) {}
            override fun onActivitySaveInstanceState(a: Activity, state: android.os.Bundle) {}
        }
        app.registerActivityLifecycleCallbacks(closer)
        dialog.setOnDismissListener { app.unregisterActivityLifecycleCallbacks(closer) }
        dialog.show()
        dialog.window?.setLayout(minOf(activity.resources.displayMetrics.widthPixels - dp(activity, 48),
            dp(activity, 420)), WRAP_CONTENT)
    }

    /** Pick one of [options]: a list in a dialog, the current one checked. */
    fun picker(activity: Activity, title: String, description: String?, options: List<String>, selected: Int,
               onPick: (Int) -> Unit) = showBox(activity) { dialog ->
        card(activity).apply {
            setPadding(0, dp(activity, 20), 0, dp(activity, 8))
            addView(text(activity, title, 20f, INK, bold).apply { setPadding(dp(activity, 20), 0, dp(activity, 20), 0) })
            if (description != null) addView(hint(activity, description).apply {
                setPadding(dp(activity, 20), dp(activity, 8), dp(activity, 20), dp(activity, 4))
            })
            options.forEachIndexed { i, label ->
                val check = icon(activity, R.drawable.ic_check, LINK, 20).apply {
                    visibility = if (i == selected) View.VISIBLE else View.INVISIBLE
                }
                addView(row(activity, label, trailing = check) {
                    dialog.dismiss()
                    onPick(i)
                }.apply {
                    setPadding(dp(activity, 20), paddingTop, dp(activity, 20), paddingBottom)
                    isSelected = i == selected
                    if (i == selected) contentDescription = context.getString(R.string.selected, label)
                })
            }
            addView(textButton(activity, activity.getString(R.string.cancel)) { dialog.dismiss() }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply {
                gravity = Gravity.END
                marginEnd = dp(activity, 8)
            })
        }
    }

    /** Ask before doing something that can't be undone: [message], then Cancel or [action]. */
    fun confirm(activity: Activity, message: String, action: String, onConfirm: () -> Unit) = showBox(activity) { dialog ->
        card(activity).apply {
            setPadding(dp(activity, 20), dp(activity, 20), dp(activity, 8), dp(activity, 8))
            addView(text(activity, message, 16f, INK).apply {
                setLineSpacing(0f, 1.2f)
                setPadding(0, 0, dp(activity, 12), dp(activity, 12))
            })
            addView(LinearLayout(activity).apply {
                gravity = Gravity.END
                addView(textButton(activity, activity.getString(R.string.cancel)) { dialog.dismiss() })
                addView(textButton(activity, action) { dialog.dismiss(); onConfirm() })
            }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
    }

    // --- Pages

    /** True from 600 dp wide (a tablet, or a large foldable): roomier layouts. */
    fun large(context: Context) = context.resources.configuration.screenWidthDp >= 600

    /** True from 840 dp wide (a tablet held sideways, a phone on its side): two columns. */
    fun wide(context: Context) = context.resources.configuration.screenWidthDp >= 840

    /** Two columns side by side, tops aligned, [left] getting [leftWeight] of the width. */
    fun columns(context: Context, left: View, right: View, leftWeight: Float = 1f, rightWeight: Float = 1f): View =
        LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(left, LinearLayout.LayoutParams(0, WRAP_CONTENT, leftWeight).apply { marginEnd = dp(context, 14) })
            addView(right, LinearLayout.LayoutParams(0, WRAP_CONTENT, rightWeight).apply { marginStart = dp(context, 14) })
        }

    /** A vertical stack, for one column of a page. */
    fun stack(context: Context, vararg views: View): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        views.forEach { addView(it, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)) }
    }

    /**
     * A scrolling page: [content] in a column that fills phones and stops at a readable width on
     * tablets (wider for two-column pages), centered. Keeps clear of the system bars. [scrollId] is the
     * scrolling view's id: with one, Android keeps its position when the screen is recreated.
     */
    fun screen(activity: Activity, content: View, scrollId: Int = View.NO_ID): View {
        val pad = dp(activity, if (large(activity)) 32 else 20)
        val maxWidth = dp(activity, when {
            wide(activity) -> 1120
            large(activity) -> 640
            else -> 560
        })
        val holder = Centered(activity, maxWidth).apply {
            setPadding(pad, dp(activity, if (large(activity)) 20 else 12), pad, dp(activity, 28))
            addView(content, LinearLayout.LayoutParams(maxWidth, WRAP_CONTENT))
        }
        val scroll = ScrollView(activity).apply {
            id = scrollId
            isFillViewport = true
            addView(holder, ViewGroup.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        // The padding goes around the scrolling view, not inside it: it has to get smaller when the keyboard
        // opens, or it doesn't scroll the text field out from under the keyboard.
        return FrameLayout(activity).apply {
            setBackgroundColor(BG)
            addView(scroll, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            fitInsets(activity, this)
        }
    }

    /** Holds one child, centered, as wide as the space allows up to [maxWidth]. */
    private class Centered(context: Context, private val maxWidth: Int) : LinearLayout(context) {
        init {
            orientation = VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val space = MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight
            getChildAt(0)?.let { (it.layoutParams as LayoutParams).width = minOf(space, maxWidth).coerceAtLeast(0) }
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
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
