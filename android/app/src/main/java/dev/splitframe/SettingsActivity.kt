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
class SettingsActivity : Activity() {

    private var shownStatus: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        title = "Settings"
        val prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
        val device = deviceNoun(this)
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun add(view: View) = column.addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        add(Metro.backBar(this, "Settings"))
        add(Metro.hint(this, "Changes apply the next time you connect.").apply { setPadding(0, dp(4), 0, 0) })

        // Two columns on wide screens: Display on the left, the rest on the right.
        val wide = Metro.wide(this)
        val left = Metro.stack(this)
        val right = Metro.stack(this)
        fun addLeft(view: View) = (if (wide) left else column).addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        fun addRight(view: View) = (if (wide) right else column).addView(view, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Display
        addLeft(Metro.sectionLabel(this, "Display"))
        val orientationHint = if (orientationFollowsTablet(this))
            "On this tablet, Android turns apps to match how you hold it, so the stream always follows the " +
                "tablet, as with auto-rotate (the rotation lock still applies)."
        else "Portrait makes the PC's monitor tall (${portraitSize()}). Auto-rotate follows the $device and " +
            "reconnects when you turn it."
        val orientation = Metro.block(this, "Orientation", Metro.segmented(this,
            options = ORIENTATION_LABELS,
            selected = ORIENTATIONS.indexOf(prefs.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0),
        ) { i -> prefs.edit().putString(KEY_ORIENTATION, ORIENTATIONS[i]).apply() }, orientationHint)
        val frameRate = Metro.block(this, "Frame rate", Metro.segmented(this,
            options = FPS_OPTIONS.map { if (it == 0) "Auto" else "$it" },
            selected = FPS_OPTIONS.indexOf(prefs.getInt(KEY_FPS, 0)).coerceAtLeast(0),
            weights = FPS_OPTIONS.map { if (it == 0) 1.4f else 1f },
        ) { i -> prefs.edit().putInt(KEY_FPS, FPS_OPTIONS[i]).apply() },
            "Auto follows this screen's ${screenRefreshRate()} Hz, and slows down if the $device can't keep up.")
        var bitrate = BITRATE_OPTIONS.indexOf(prefs.getInt(KEY_BITRATE_MBPS, 0)).coerceAtLeast(0)
        val (quality, qualityValue) = Metro.valueRow(this, "Video quality", BITRATE_LABELS[bitrate]) {}
        quality.setOnClickListener {
            Metro.picker(this, "Video quality",
                "Auto starts at the PC's setting (20 Mbit/s unless changed there) and lowers it when the network " +
                    "can't keep up. A number is used as it is: higher is sharper. USB or 5 GHz Wi-Fi: 20–50. " +
                    "Busy or 2.4 GHz Wi-Fi: 5–10.",
                BITRATE_LABELS, bitrate) { i ->
                bitrate = i
                prefs.edit().putInt(KEY_BITRATE_MBPS, BITRATE_OPTIONS[i]).apply()
                qualityValue.text = BITRATE_LABELS[i]
            }
        }
        val themeIndex = if (Metro.theme(this) == Metro.THEME_LIGHT) 1 else 0
        val (theme, _) = Metro.valueRow(this, "Theme", THEME_LABELS[themeIndex]) {}
        theme.setOnClickListener {
            Metro.picker(this, "Theme", "For these screens. The stream always has a black background.",
                THEME_LABELS, themeIndex) { i ->
                if (i != themeIndex) {
                    prefs.edit().putString(KEY_THEME, if (i == 1) Metro.THEME_LIGHT else Metro.THEME_DARK).apply()
                    recreate()
                }
            }
        }
        addLeft(Metro.group(this, listOf(orientation, frameRate, quality, theme)))

        // --- While connected
        addRight(Metro.sectionLabel(this, "While connected"))
        var pen = PEN_MODES.indexOf(prefs.getString(KEY_PEN, PEN_INK)).coerceAtLeast(0)
        val (penRow, penValue) = Metro.valueRow(this, "Pen", PEN_LABELS[pen]) {}
        penRow.setOnClickListener {
            Metro.picker(this, "Pen",
                "Drawing pen gives pressure and tilt in programs that support a pen, such as Krita. If a program " +
                    "ignores the pen, choose Mouse: the pen then works everywhere the mouse does, without pressure.",
                PEN_LABELS, pen) { i ->
                pen = i
                prefs.edit().putString(KEY_PEN, PEN_MODES[i]).apply()
                penValue.text = PEN_LABELS[i]
            }
        }
        addRight(Metro.group(this, listOf(
            penRow,
            Metro.switchRow(this, "Play the PC's sound", "On this $device", prefs.getBoolean(KEY_AUDIO, true)) { on ->
                prefs.edit().putBoolean(KEY_AUDIO, on).apply()
            },
            Metro.switchRow(this, "Share copied text", "Passwords that apps mark as private aren't shared",
                prefs.getBoolean(KEY_CLIPBOARD, true)) { on ->
                prefs.edit().putBoolean(KEY_CLIPBOARD, on).apply()
            },
            Metro.switchRow(this, "Show stats", "Frame rate, bitrate and delay, in a corner",
                prefs.getBoolean(KEY_STATS, false)) { on ->
                prefs.edit().putBoolean(KEY_STATS, on).apply()
            },
        )))

        // --- Paired PCs
        addRight(Metro.sectionLabel(this, "Paired PCs"))
        val paired = Pairing.pairedNames(this)
        val pairedRows = ArrayList<View>()
        if (paired.isEmpty()) {
            pairedRows.add(Metro.row(this, "None yet", "A PC pairs the first time this $device connects: over USB " +
                "by itself, over Wi-Fi once you allow it on the PC."))
        } else {
            paired.forEach { pairedRows.add(Metro.row(this, it, iconRes = R.drawable.ic_monitor)) }
            pairedRows.add(LinearLayout(this).apply {
                gravity = Gravity.END
                setPadding(0, dp(2), dp(6), dp(2))
                addView(Metro.textButton(context, "Forget all") {
                    Metro.confirm(this@SettingsActivity,
                        "Forget every PC? Each one will ask you to allow this $device again.", "Forget") {
                        Pairing.forgetAll(this@SettingsActivity)
                        recreate()
                    }
                })
            })
        }
        pairedRows.add(Metro.row(this, "Get Splitframe for a computer", "${MainActivity.COMPUTER_PAGE} · tap to send the link",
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
        add(Metro.hint(this, "The connection to the PC is encrypted. A PC streams only to devices it has paired " +
            "with.\n\nSplitframe ${info.versionName}$source").apply {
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
        val mode = display?.mode ?: return "e.g. 1600×2560"
        val (w, h) = mode.physicalWidth to mode.physicalHeight
        return "${minOf(w, h)}×${maxOf(w, h)} here"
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
        val PEN_LABELS = listOf("Drawing pen", "Mouse")
        val THEME_LABELS = listOf("Dark", "Light")
        const val ORIENTATION_LANDSCAPE = "landscape"
        const val ORIENTATION_PORTRAIT = "portrait"
        const val ORIENTATION_AUTO = "auto"
        val ORIENTATIONS = listOf(ORIENTATION_LANDSCAPE, ORIENTATION_PORTRAIT, ORIENTATION_AUTO)
        val ORIENTATION_LABELS = listOf("Landscape", "Portrait", "Auto-rotate")
        val FPS_OPTIONS = listOf(0, 30, 60, 90, 120)
        val BITRATE_OPTIONS = listOf(0, 5, 10, 20, 30, 50, 80)
        val BITRATE_LABELS = BITRATE_OPTIONS.map { if (it == 0) "Auto" else "$it Mbit/s" }

        /** What to call this device in the app's text: "tablet" from 600 dp up (Android's own line), else "phone". */
        fun deviceNoun(context: Context): String =
            if (context.resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone"

        /**
         * Android 16 and later ignore an app's fixed orientation on large screens (600 dp and wider, for
         * apps targeting API 36): there, the stream follows the tablet's orientation whatever the setting.
         */
        fun orientationFollowsTablet(context: Context): Boolean =
            Build.VERSION.SDK_INT >= 36 && context.resources.configuration.smallestScreenWidthDp >= 600

        /** One-line summary for the connection screen. */
        fun summary(context: Context): String {
            val p = context.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            val fps = p.getInt(KEY_FPS, 0).let { if (it == 0) "Auto fps" else "$it fps" }
            val rate = p.getInt(KEY_BITRATE_MBPS, 0).let { if (it == 0) "Auto quality" else "$it Mbit/s" }
            val sound = if (p.getBoolean(KEY_AUDIO, true)) "Sound on" else "Sound off"
            val orientation = if (orientationFollowsTablet(context)) "Auto-rotate" else ORIENTATION_LABELS[
                ORIENTATIONS.indexOf(p.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0)]
            return "$orientation · $fps · $rate · $sound"
        }
    }
}
