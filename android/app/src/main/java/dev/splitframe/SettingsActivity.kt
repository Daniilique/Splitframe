package dev.splitframe

import android.app.Activity
import android.content.Context
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.LinearLayout
import android.widget.ScrollView

/** Stream settings. They're sent to the PC on connect, so changes apply from the next connection. */
class SettingsActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        title = "Settings"
        val prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
        val device = deviceNoun(this)
        val pad = Metro.dp(this, 24)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        // Text and toggles stop at a readable width on big screens.
        val readable = minOf(resources.displayMetrics.widthPixels - 2 * pad, Metro.dp(this, 720))
        fun add(view: android.view.View) = column.addView(view, LinearLayout.LayoutParams(
            if (view is android.widget.TextView || view is LinearLayout) readable else MATCH_PARENT, WRAP_CONTENT))

        add(Metro.appName(this))
        add(Metro.pageTitle(this, "settings"))
        add(Metro.hint(this, "Changes apply the next time you connect."))

        // --- Orientation
        add(Metro.heading(this, "orientation"))
        add(Metro.choices(this,
            options = ORIENTATION_LABELS.map { it.lowercase() },
            selected = ORIENTATIONS.indexOf(prefs.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0),
        ) { i -> prefs.edit().putString(KEY_ORIENTATION, ORIENTATIONS[i]).apply() })
        add(Metro.hint(this, "Portrait makes the PC's virtual monitor tall (${portraitSize()}) — good for " +
            "documents, code and chat. Auto-rotate follows the $device and reconnects when you turn it " +
            "(respects the $device's rotation lock). In Windows, arrange the monitor in Display settings " +
            "after the first portrait connection."))
        if (orientationFollowsTablet(this)) {
            add(Metro.hint(this, "On this tablet, Android chooses the orientation of apps on large screens, so " +
                "the stream always follows how you hold the tablet, as with auto-rotate. The tablet's " +
                "rotation lock still applies."))
        }

        // --- Frame rate
        add(Metro.heading(this, "frame rate"))
        add(Metro.choices(this,
            options = FPS_OPTIONS.map { if (it == 0) "auto" else "$it fps" },
            selected = FPS_OPTIONS.indexOf(prefs.getInt(KEY_FPS, 0)).coerceAtLeast(0),
        ) { i -> prefs.edit().putInt(KEY_FPS, FPS_OPTIONS[i]).apply() })
        add(Metro.hint(this, "Auto uses the PC's setting (60 unless the host was started with --fps), but no " +
            "more than this screen shows, and less if this $device can't decode that many: the PC then lowers " +
            "it by itself. " +
            "This screen refreshes at ${screenRefreshRate()} Hz; going higher than that doesn't help. " +
            "Higher frame rates feel smoother but need more bandwidth and GPU time."))

        // --- Bitrate
        add(Metro.heading(this, "video quality"))
        add(Metro.choices(this,
            options = BITRATE_OPTIONS.map { if (it == 0) "auto" else "$it Mbit/s" },
            selected = BITRATE_OPTIONS.indexOf(prefs.getInt(KEY_BITRATE_MBPS, 0)).coerceAtLeast(0),
        ) { i -> prefs.edit().putInt(KEY_BITRATE_MBPS, BITRATE_OPTIONS[i]).apply() })
        add(Metro.hint(this, "The bitrate. Auto starts at the PC's setting (20 Mbit/s unless the host was started " +
            "with --bitrate) and lowers it by itself when the network can't keep up, then tries higher again " +
            "later. A number is used as it is: higher is sharper, especially for text and fast motion. USB or " +
            "5 GHz Wi-Fi: 20–50. Busy or 2.4 GHz Wi-Fi: 5–10."))

        // --- Pen
        add(Metro.heading(this, "pen"))
        add(Metro.choices(this,
            options = PEN_LABELS,
            selected = PEN_MODES.indexOf(prefs.getString(KEY_PEN, PEN_INK)).coerceAtLeast(0),
        ) { i -> prefs.edit().putString(KEY_PEN, PEN_MODES[i]).apply() })
        add(Metro.hint(this, "Windows Ink gives pressure and tilt, and works in Paint, OneNote, Krita and most " +
            "apps. If an app ignores the pen (some Photoshop setups do), choose mouse: the pen then works " +
            "everywhere the mouse does, without pressure."))

        // --- Theme
        add(Metro.heading(this, "theme"))
        add(Metro.choices(this,
            options = listOf("dark", "light"),
            selected = if (Metro.theme(this) == Metro.THEME_LIGHT) 1 else 0,
        ) { i ->
            prefs.edit().putString(KEY_THEME, if (i == 1) Metro.THEME_LIGHT else Metro.THEME_DARK).apply()
            recreate()
        })
        add(Metro.hint(this, "For these screens. The stream itself always has a black background."))

        // --- Sound
        add(Metro.heading(this, "sound"))
        add(Metro.toggle(this, "Play the PC's sound on this $device", prefs.getBoolean(KEY_AUDIO, true)) { on ->
            prefs.edit().putBoolean(KEY_AUDIO, on).apply()
        })

        // --- Clipboard
        add(Metro.heading(this, "clipboard"))
        add(Metro.toggle(this, "Share copied text with the PC", prefs.getBoolean(KEY_CLIPBOARD, true)) { on ->
            prefs.edit().putBoolean(KEY_CLIPBOARD, on).apply()
        })
        add(Metro.hint(this, "While connected, text you copy on the PC can be pasted here, and the other way " +
            "round. Passwords that apps mark as private stay where they were copied. Needs Splitframe 0.10 or " +
            "later on the PC."))

        // --- Overlay
        add(Metro.heading(this, "overlay"))
        add(Metro.toggle(this, "Show stats (frame rate, bitrate, latency)", prefs.getBoolean(KEY_STATS, false)) { on ->
            prefs.edit().putBoolean(KEY_STATS, on).apply()
        })
        add(Metro.hint(this, "Latency is measured from when the PC finishes encoding a frame until the " +
            "$device shows it. Capture and encoding on the PC (usually a few ms) aren't included."))

        // --- Paired PCs
        add(Metro.heading(this, "paired pcs"))
        val paired = Pairing.pairedNames(this)
        add(Metro.hint(this, if (paired.isEmpty()) "None yet. The first time this $device connects to a PC, " +
            "they pair: over USB by themselves, over Wi-Fi once you allow it on the PC."
            else paired.joinToString("\n")))
        if (paired.isNotEmpty()) {
            column.addView(Metro.button(this, "forget all") {
                android.app.AlertDialog.Builder(this)
                    .setMessage("Forget every PC? Each one will ask you to allow this $device again.")
                    .setPositiveButton("Forget") { _, _ -> Pairing.forgetAll(this); recreate() }
                    .setNegativeButton("Cancel", null)
                    .show()
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = Metro.dp(this@SettingsActivity, 8) })
        }
        add(Metro.hint(this, "The connection to the PC is encrypted. A PC streams only to devices it has " +
            "paired with, and this $device sends its key only to the PC it got it from."))

        // --- About
        add(Metro.heading(this, "about"))
        val info = packageManager.getPackageInfo(packageName, 0)
        add(Metro.hint(this, "Splitframe ${info.versionName}\nhttps://github.com/Daniilique/Splitframe"))

        val scroll = ScrollView(this).apply {
            setBackgroundColor(Metro.BG)
            id = SCROLL_ID // so the scroll position survives switching the theme
            addView(column)
        }
        Metro.fitInsets(this, scroll)
        setContentView(scroll)
    }

    /** This screen's full resolution, portrait way up (e.g. 1600×2560): the size of a portrait monitor. */
    private fun portraitSize(): String {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        val mode = display?.mode ?: return "e.g. 1600×2560"
        val (w, h) = mode.physicalWidth to mode.physicalHeight
        return "${minOf(w, h)}×${maxOf(w, h)} here"
    }

    private fun screenRefreshRate(): Int {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        return Math.round(display?.refreshRate ?: 60f)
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
        val PEN_LABELS = listOf("windows ink", "mouse")
        const val ORIENTATION_LANDSCAPE = "landscape"
        const val ORIENTATION_PORTRAIT = "portrait"
        const val ORIENTATION_AUTO = "auto"
        val ORIENTATIONS = listOf(ORIENTATION_LANDSCAPE, ORIENTATION_PORTRAIT, ORIENTATION_AUTO)
        val ORIENTATION_LABELS = listOf("Landscape", "Portrait", "Auto-rotate")
        val FPS_OPTIONS = listOf(0, 30, 60, 90, 120)
        val BITRATE_OPTIONS = listOf(0, 5, 10, 20, 30, 50, 80)

        /**
         * Android 16 and later ignore an app's fixed orientation on large screens (600 dp and wider, for
         * apps targeting API 36): there, the stream follows the tablet's orientation whatever the setting.
         */
        /** What to call this device in the app's text: "tablet" from 600 dp up (Android's own line), else "phone". */
        fun deviceNoun(context: Context): String =
            if (context.resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone"

        fun orientationFollowsTablet(context: Context): Boolean =
            Build.VERSION.SDK_INT >= 36 && context.resources.configuration.smallestScreenWidthDp >= 600

        /** One-line summary for the connection screen. */
        fun summary(context: Context): String {
            val p = context.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            val fps = p.getInt(KEY_FPS, 0).let { if (it == 0) "auto fps" else "$it fps" }
            val rate = p.getInt(KEY_BITRATE_MBPS, 0).let { if (it == 0) "auto bitrate" else "$it Mbit/s" }
            val sound = if (p.getBoolean(KEY_AUDIO, true)) "sound on" else "sound off"
            val orientation = if (orientationFollowsTablet(context)) "auto-rotate" else ORIENTATION_LABELS[
                ORIENTATIONS.indexOf(p.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0)].lowercase()
            return "$orientation · $fps · $rate · $sound"
        }
    }
}
