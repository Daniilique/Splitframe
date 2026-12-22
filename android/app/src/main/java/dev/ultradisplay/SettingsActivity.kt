package dev.ultradisplay

import android.app.Activity
import android.content.Context
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.CheckBox
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView

/** Stream settings. They're sent to the PC on connect, so changes apply from the next connection. */
class SettingsActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = "Settings"
        val prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
        val pad = dp(24)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }

        column.addView(TextView(this).apply {
            text = "Settings"
            textSize = 28f
            typeface = Typeface.DEFAULT_BOLD
        })
        column.addView(hint("Changes apply the next time you connect."))

        // --- Orientation
        column.addView(heading("Orientation"))
        column.addView(choices(
            options = ORIENTATION_LABELS,
            selected = ORIENTATIONS.indexOf(prefs.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0),
        ) { i -> prefs.edit().putString(KEY_ORIENTATION, ORIENTATIONS[i]).apply() })
        column.addView(hint("Portrait makes the PC's virtual monitor tall (e.g. 1600×2560) — good for " +
            "documents, code and chat. Auto-rotate follows the tablet and reconnects when you turn it " +
            "(respects the tablet's rotation lock). In Windows, arrange the monitor in Display settings " +
            "after the first portrait connection."))

        // --- Frame rate
        column.addView(heading("Frame rate"))
        column.addView(choices(
            options = FPS_OPTIONS.map { if (it == 0) "Auto" else "$it fps" },
            selected = FPS_OPTIONS.indexOf(prefs.getInt(KEY_FPS, 0)).coerceAtLeast(0),
        ) { i -> prefs.edit().putInt(KEY_FPS, FPS_OPTIONS[i]).apply() })
        column.addView(hint("Auto uses the PC's setting (60 unless the host was started with --fps). " +
            "This screen refreshes at ${screenRefreshRate()} Hz; going higher than that doesn't help. " +
            "Higher frame rates feel smoother but need more bandwidth and GPU time."))

        // --- Bitrate
        column.addView(heading("Video quality (bitrate)"))
        column.addView(choices(
            options = BITRATE_OPTIONS.map { if (it == 0) "Auto" else "$it Mbit/s" },
            selected = BITRATE_OPTIONS.indexOf(prefs.getInt(KEY_BITRATE_MBPS, 0)).coerceAtLeast(0),
        ) { i -> prefs.edit().putInt(KEY_BITRATE_MBPS, BITRATE_OPTIONS[i]).apply() })
        column.addView(hint("Auto uses the PC's setting (20 Mbit/s unless the host was started with --bitrate). " +
            "Higher is sharper, especially for text and fast motion. USB or 5 GHz Wi-Fi: 20–50. " +
            "Busy or 2.4 GHz Wi-Fi: 5–10. If the picture stutters or lags, go lower."))

        // --- Sound
        column.addView(heading("Sound"))
        column.addView(CheckBox(this).apply {
            text = "Play the PC's sound on this tablet"
            isChecked = prefs.getBoolean(KEY_AUDIO, true)
            setOnCheckedChangeListener { _, on -> prefs.edit().putBoolean(KEY_AUDIO, on).apply() }
        })

        // --- Overlay
        column.addView(heading("Overlay"))
        column.addView(CheckBox(this).apply {
            text = "Show stats (frame rate, bitrate, latency)"
            isChecked = prefs.getBoolean(KEY_STATS, false)
            setOnCheckedChangeListener { _, on -> prefs.edit().putBoolean(KEY_STATS, on).apply() }
        })
        column.addView(hint("Latency is measured from when the PC finishes encoding a frame until the " +
            "tablet shows it. Capture and encoding on the PC (usually a few ms) aren't included."))

        setContentView(ScrollView(this).apply { addView(column) })
    }

    /** A horizontal row of radio buttons (scrolls on narrow screens). */
    private fun choices(options: List<String>, selected: Int, onSelect: (Int) -> Unit) =
        HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            val group = RadioGroup(this@SettingsActivity).apply { orientation = RadioGroup.HORIZONTAL }
            options.forEachIndexed { i, label ->
                group.addView(RadioButton(this@SettingsActivity).apply {
                    id = i + 1
                    text = label
                    setPadding(0, 0, dp(16), 0)
                })
            }
            group.check(selected + 1)
            group.setOnCheckedChangeListener { _, id -> onSelect(id - 1) }
            addView(group)
        }

    private fun screenRefreshRate(): Int {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        return Math.round(display?.refreshRate ?: 60f)
    }

    private fun heading(text: String) = TextView(this).apply {
        this.text = text
        textSize = 18f
        typeface = Typeface.DEFAULT_BOLD
        setPadding(0, dp(24), 0, dp(4))
    }

    private fun hint(text: String) = TextView(this).apply {
        this.text = text
        alpha = 0.7f
        setPadding(0, dp(4), 0, 0)
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    companion object {
        const val KEY_FPS = "fps"                 // 0 = auto (host decides)
        const val KEY_BITRATE_MBPS = "bitrate"    // 0 = auto (host decides)
        const val KEY_AUDIO = "audio"
        const val KEY_STATS = "stats"
        const val KEY_ORIENTATION = "orientation"
        const val ORIENTATION_LANDSCAPE = "landscape"
        const val ORIENTATION_PORTRAIT = "portrait"
        const val ORIENTATION_AUTO = "auto"
        val ORIENTATIONS = listOf(ORIENTATION_LANDSCAPE, ORIENTATION_PORTRAIT, ORIENTATION_AUTO)
        val ORIENTATION_LABELS = listOf("Landscape", "Portrait", "Auto-rotate")
        val FPS_OPTIONS = listOf(0, 30, 60, 90, 120)
        val BITRATE_OPTIONS = listOf(0, 5, 10, 20, 30, 50, 80)

        /** One-line summary for the connection screen. */
        fun summary(context: Context): String {
            val p = context.getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            val fps = p.getInt(KEY_FPS, 0).let { if (it == 0) "auto fps" else "$it fps" }
            val rate = p.getInt(KEY_BITRATE_MBPS, 0).let { if (it == 0) "auto bitrate" else "$it Mbit/s" }
            val sound = if (p.getBoolean(KEY_AUDIO, true)) "sound on" else "sound off"
            val orientation = ORIENTATION_LABELS[
                ORIENTATIONS.indexOf(p.getString(KEY_ORIENTATION, ORIENTATION_LANDSCAPE)).coerceAtLeast(0)].lowercase()
            return "$orientation · $fps · $rate · $sound"
        }
    }
}
