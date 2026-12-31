package dev.splitframe

import android.app.Activity
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.LinearLayout

/** Stream settings. They're sent to the PC on connect, so changes apply from the next connection. */
class SettingsActivity : LocalizedActivity() {

    private var shownStatus: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        title = getString(R.string.settings)
        val prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun add(view: View) = column.addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        add(Metro.backBar(this, getString(R.string.settings)))
        add(Metro.hint(this, getString(R.string.settings_intro)).apply { setPadding(0, dp(4), 0, 0) })

        // Two columns on wide screens: Display on the left, the rest on the right.
        val wide = Metro.wide(this)
        val left = Metro.stack(this)
        val right = Metro.stack(this)
        fun addLeft(view: View) = (if (wide) left else column).addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        fun addRight(view: View) = (if (wide) right else column).addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Display
        addLeft(Metro.sectionLabel(this, getString(R.string.section_display)))
        val orientationHint = if (orientationFollowsTablet(this)) getString(R.string.orientation_follows)
        else getString(perDevice(this, R.string.orientation_hint_tablet, R.string.orientation_hint_phone), portraitSize())
        val orientation = Metro.block(this, getString(R.string.orientation), Metro.segmented(this,
            options = ORIENTATION_LABELS.map { getString(it) },
            selected = ORIENTATIONS.indexOf(prefs.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0),
            weights = listOf(1f, 1f, 1.2f), // "Automatique" is the longest
        ) { i -> prefs.edit().putString(KEY_ORIENTATION, ORIENTATIONS[i]).apply() }, orientationHint)
        val frameRate = Metro.block(this, getString(R.string.frame_rate), Metro.segmented(this,
            options = FPS_OPTIONS.map { if (it == 0) getString(R.string.auto) else "$it" },
            selected = FPS_OPTIONS.indexOf(prefs.getInt(KEY_FPS, 0)).coerceAtLeast(0),
            weights = FPS_OPTIONS.map { if (it == 0) 1.4f else 1f },
        ) { i -> prefs.edit().putInt(KEY_FPS, FPS_OPTIONS[i]).apply() },
            getString(perDevice(this, R.string.frame_rate_hint_tablet, R.string.frame_rate_hint_phone), screenRefreshRate()))
        var bitrate = BITRATE_OPTIONS.indexOf(prefs.getInt(KEY_BITRATE_MBPS, 0)).coerceAtLeast(0)
        val bitrates = BITRATE_OPTIONS.map { if (it == 0) getString(R.string.auto) else getString(R.string.mbit, it) }
        val (quality, qualityValue) = Metro.valueRow(this, getString(R.string.quality), bitrates[bitrate]) {}
        quality.setOnClickListener {
            Metro.picker(this, getString(R.string.quality), getString(R.string.quality_text),
                bitrates, bitrate) { i ->
                bitrate = i
                prefs.edit().putInt(KEY_BITRATE_MBPS, BITRATE_OPTIONS[i]).apply()
                qualityValue.text = bitrates[i]
            }
        }
        val themeIndex = if (Metro.theme(this) == Metro.THEME_LIGHT) 1 else 0
        val themes = listOf(getString(R.string.theme_dark), getString(R.string.theme_light))
        val (theme, _) = Metro.valueRow(this, getString(R.string.theme), themes[themeIndex]) {}
        theme.setOnClickListener {
            Metro.picker(this, getString(R.string.theme), getString(R.string.theme_text),
                themes, themeIndex) { i ->
                if (i != themeIndex) {
                    prefs.edit().putString(KEY_THEME, if (i == 1) Metro.THEME_LIGHT else Metro.THEME_DARK).apply()
                    recreate()
                }
            }
        }
        val languages = Language.names(this)
        val languageIndex = Language.index(this)
        val (language, _) = Metro.valueRow(this, getString(R.string.language), languages[languageIndex]) {}
        language.setOnClickListener {
            Metro.picker(this, getString(R.string.language), null, languages, languageIndex) { i ->
                if (i != languageIndex) Language.pick(this, i)
            }
        }
        addLeft(Metro.group(this, listOf(orientation, frameRate, quality, theme, language)))

        // --- While connected
        addRight(Metro.sectionLabel(this, getString(R.string.section_connected)))
        var pen = PEN_MODES.indexOf(prefs.getString(KEY_PEN, PEN_INK)).coerceAtLeast(0)
        val pens = listOf(getString(R.string.pen_ink), getString(R.string.pen_mouse))
        val (penRow, penValue) = Metro.valueRow(this, getString(R.string.pen), pens[pen]) {}
        penRow.setOnClickListener {
            Metro.picker(this, getString(R.string.pen), getString(R.string.pen_text),
                pens, pen) { i ->
                pen = i
                prefs.edit().putString(KEY_PEN, PEN_MODES[i]).apply()
                penValue.text = pens[i]
            }
        }
        addRight(Metro.group(this, listOf(
            penRow,
            Metro.switchRow(this, getString(R.string.sound),
                getString(perDevice(this, R.string.sound_text_tablet, R.string.sound_text_phone)), prefs.getBoolean(KEY_AUDIO, true)) { on ->
                prefs.edit().putBoolean(KEY_AUDIO, on).apply()
            },
            Metro.switchRow(this, getString(R.string.clipboard), getString(R.string.clipboard_text),
                prefs.getBoolean(KEY_CLIPBOARD, true)) { on ->
                prefs.edit().putBoolean(KEY_CLIPBOARD, on).apply()
            },
            Metro.switchRow(this, getString(R.string.stats), getString(R.string.stats_text),
                prefs.getBoolean(KEY_STATS, false)) { on ->
                prefs.edit().putBoolean(KEY_STATS, on).apply()
            },
        )))

        // --- Paired PCs
        addRight(Metro.sectionLabel(this, getString(R.string.section_paired)))
        val paired = Pairing.pairedNames(this)
        val pairedRows = ArrayList<View>()
        if (paired.isEmpty()) {
            pairedRows.add(Metro.row(this, getString(R.string.paired_none),
                getString(perDevice(this, R.string.paired_none_text_tablet, R.string.paired_none_text_phone))))
        } else {
            paired.forEach { pairedRows.add(Metro.row(this, it, iconRes = R.drawable.ic_monitor)) }
            pairedRows.add(LinearLayout(this).apply {
                gravity = Gravity.END
                setPadding(0, dp(2), dp(6), dp(2))
                addView(Metro.textButton(context, context.getString(R.string.forget_all)) {
                    Metro.confirm(this@SettingsActivity,
                        getString(perDevice(context, R.string.forget_question_tablet, R.string.forget_question_phone)),
                        getString(R.string.forget)) {
                        Pairing.forgetAll(this@SettingsActivity)
                        recreate()
                    }
                })
            })
        }
        pairedRows.add(Metro.row(this, getString(R.string.computer_row),
            getString(R.string.computer_row_text, MainActivity.COMPUTER_PAGE),
            trailing = Metro.icon(this, R.drawable.ic_chevron, Metro.HINT, 18)) { MainActivity.sendComputerPage(this) })
        addRight(Metro.group(this, pairedRows))
        if (wide) add(Metro.columns(this, left, right))

        // --- The trial or purchase (only in the app from Google Play)
        Unlock.status(this)?.let { status ->
            shownStatus = status.title
            add(Metro.sectionLabel(this, "Splitframe"))
            add(Metro.group(this, listOf(Metro.row(this, status.title, status.text,
                trailing = Metro.icon(this, R.drawable.ic_chevron, Metro.HINT, 18)) { Unlock.open(this) })))
        }

        // --- About
        val info = packageManager.getPackageInfo(packageName, 0)
        // Not in the app from Google Play: that page has this app too, free and outside Play.
        val source = if (BuildConfig.SELF_UPDATE) " · github.com/Daniilique/Splitframe" else ""
        add(Metro.hint(this, getString(R.string.about) + "\n\nSplitframe ${info.versionName}$source").apply {
            gravity = Gravity.CENTER
            setPadding(dp(8), dp(28), dp(8), 0)
        })

        setContentView(Metro.screen(this, column, SCROLL_ID)) // the id: the scroll position survives switching the theme
    }

    override fun onRestart() {
        super.onRestart()
        if (Unlock.status(this)?.title != shownStatus) recreate() // just bought
    }

    private fun dp(v: Int) = Metro.dp(this, v)

    /** This screen's full resolution, portrait way up (e.g. 1600×2560): the size of a portrait monitor. */
    private fun portraitSize(): String {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        val mode = display?.mode ?: return getString(R.string.size_example)
        val (w, h) = mode.physicalWidth to mode.physicalHeight
        return getString(R.string.size_here, "${minOf(w, h)}×${maxOf(w, h)}")
    }

    /** The fastest rate at this resolution: what the stream asks for (DisplayActivity.preferFastestRefresh),
     *  even when an adaptive screen runs this settings screen slower. */
    private fun screenRefreshRate(): Int {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        display ?: return 60
        val current = display.mode
        val fastest = display.supportedModes
            .filter { it.physicalWidth == current.physicalWidth && it.physicalHeight == current.physicalHeight }
            .maxOfOrNull { it.refreshRate } ?: display.refreshRate
        return Math.round(maxOf(fastest, display.refreshRate))
    }

    companion object {
        const val KEY_FPS = "fps"                 // 0 = auto (host decides)
        const val KEY_BITRATE_MBPS = "bitrate"    // 0 = auto (host decides)
        const val KEY_AUDIO = "audio"
        const val KEY_CLIPBOARD = "clipboard"
        const val KEY_STATS = "stats"
        const val KEY_ORIENTATION = "orientation"
        const val KEY_PEN = "pen"
        const val KEY_THEME = "theme"
        private const val SCROLL_ID = 0x5c011
        const val PEN_INK = "ink"
        const val PEN_MOUSE = "mouse"
        val PEN_MODES = listOf(PEN_INK, PEN_MOUSE)
        const val ORIENTATION_LANDSCAPE = "landscape"
        const val ORIENTATION_PORTRAIT = "portrait"
        const val ORIENTATION_AUTO = "auto"
        val ORIENTATIONS = listOf(ORIENTATION_LANDSCAPE, ORIENTATION_PORTRAIT, ORIENTATION_AUTO)
        val ORIENTATION_LABELS = listOf(R.string.orientation_landscape, R.string.orientation_portrait, R.string.orientation_auto)
        val FPS_OPTIONS = listOf(0, 30, 60, 90, 120)
        val BITRATE_OPTIONS = listOf(0, 5, 10, 20, 30, 50, 80)

        /** The text that calls this device a tablet from 600 dp up (Android's own line), else the one with "phone".
         *  Whole sentences, because in many languages the words around it change too. */
        fun perDevice(context: Context, tablet: Int, phone: Int): Int =
            if (context.resources.configuration.smallestScreenWidthDp >= 600) tablet else phone

        /**
         * Android 16 and later ignore an app's fixed orientation on large screens (600 dp and wider, for
         * apps targeting API 36): there, the stream follows the tablet's orientation whatever the setting.
         */
        fun orientationFollowsTablet(context: Context): Boolean =
            Build.VERSION.SDK_INT >= 36 && context.resources.configuration.smallestScreenWidthDp >= 600

        /** One-line summary for the connection screen. */
        fun summary(context: Context): String {
            val p = context.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            val fps = p.getInt(KEY_FPS, 0).let { if (it == 0) context.getString(R.string.summary_auto_fps) else context.getString(R.string.summary_fps, it) }
            val rate = p.getInt(KEY_BITRATE_MBPS, 0).let { if (it == 0) context.getString(R.string.summary_auto_quality) else context.getString(R.string.mbit, it) }
            val sound = context.getString(
                if (p.getBoolean(KEY_AUDIO, true)) R.string.summary_sound_on else R.string.summary_sound_off)
            val orientation = context.getString(if (orientationFollowsTablet(context)) R.string.orientation_auto
                else ORIENTATION_LABELS[ORIENTATIONS.indexOf(p.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0)])
            return "$orientation · $fps · $rate · $sound"
        }
    }
}
