package dev.splitframe

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Connection screen: pick a PC found on Wi-Fi, USB, or type an address, then open the display. */
class MainActivity : Activity(), HostDiscovery.Listener {

    private lateinit var hostField: EditText
    private lateinit var portField: EditText
    private lateinit var tiles: Metro.TileGrid
    private lateinit var settingsTile: Metro.Tile
    private lateinit var scanTile: Metro.Tile
    private lateinit var updateButton: TextView
    private lateinit var discovery: HostDiscovery
    private var offeredUpdate = 0L
    private var appliedTheme = Metro.THEME_DARK

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        appliedTheme = Metro.theme(this)
        discovery = HostDiscovery(this)
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val pad = dp(24)

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }

        column.addView(Metro.appName(this))
        column.addView(Metro.pageTitle(this, "connect"))

        // Shown when a PC on Wi-Fi hands out a newer version of this app.
        updateButton = TextView(this).apply {
            textSize = 16f
            setTextColor(Color.WHITE)
            background = Metro.flat(Metro.ACCENT, Metro.ACCENT_PRESSED)
            minHeight = dp(48)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
            isClickable = true
            isFocusable = true
            visibility = View.GONE
        }
        column.addView(updateButton, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply {
            bottomMargin = dp(16)
        })

        // --- Tiles: USB, the PCs found on Wi-Fi, then scanning and settings.
        tiles = Metro.TileGrid(this)
        scanTile = Metro.tile(this, "wi-fi", "scan again", null, Metro.TILE, Metro.TILE_PRESSED) { startScan() }
        settingsTile = Metro.tile(this, "settings", "stream", null, Metro.TILE, Metro.TILE_PRESSED) {
            startActivity(Intent(this@MainActivity, SettingsActivity::class.java))
        }
        column.addView(tiles, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Manual address
        column.addView(Metro.heading(this, "manual address"))
        column.addView(label("host address"))
        hostField = Metro.field(this).apply {
            setText(prefs.getString(KEY_HOST, DEFAULT_HOST))
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        column.addView(hostField, fieldParams())

        column.addView(label("port"))
        portField = Metro.field(this).apply {
            setText(prefs.getInt(KEY_PORT, DEFAULT_PORT).toString())
            inputType = InputType.TYPE_CLASS_NUMBER
        }
        column.addView(portField, fieldParams())

        column.addView(Metro.button(this, "connect") { connectManual() },
            LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(16) })

        // --- Help
        column.addView(Metro.heading(this, "help"))
        column.addView(Metro.hint(this,
            "Wi-Fi: PCs running Splitframe on the same network appear above. If yours " +
                "doesn't, type the address Splitframe shows on the PC.\n\n" +
                "USB: turn on USB debugging (Settings > Developer options) and plug in the cable; " +
                "the PC takes care of the rest.\n\n" +
                "To disconnect, tap ✕ disconnect in the corner (swipe in from the top edge to show it) or press Back."))

        val scroll = ScrollView(this).apply {
            setBackgroundColor(Metro.BG)
            isFillViewport = true
            addView(column)
        }
        Metro.fitInsets(this, scroll)
        setContentView(scroll)

        // The PC's host opens the app like this right after installing it over USB: connect straight away.
        if (savedInstanceState == null && intent.getBooleanExtra(EXTRA_CONNECT_USB, false)) {
            val port = intent.getIntExtra(EXTRA_PORT, DEFAULT_PORT)
            intent.removeExtra(EXTRA_CONNECT_USB)
            connect(DEFAULT_HOST, port, "this PC")
        }
    }

    override fun onResume() {
        super.onResume()
        if (Metro.theme(this) != appliedTheme) {
            recreate() // the theme was changed in Settings
            return
        }
        settingsTile.setSubtitle(SettingsActivity.summary(this))
        startScan()
    }

    override fun onPause() {
        super.onPause()
        discovery.stop()
    }

    private fun startScan() {
        tiles.removeAllViews()
        tiles.addView(hostTile("usb cable", "USB", "this PC, over the cable", DEFAULT_HOST, DEFAULT_PORT, "this PC"))
        tiles.addView(scanTile)
        tiles.addView(settingsTile)
        scanTile.titleView.text = "searching…"
        scanTile.setSubtitle("looking for PCs on Wi-Fi")
        scanTile.isEnabled = false
        discovery.scan(this)
    }

    override fun onHostFound(host: HostDiscovery.Host) {
        // Found PCs go after the USB tile, before the scan and settings tiles.
        val paired = when {
            host.fingerprint == null -> "" // an older Splitframe on the PC
            Pairing.isPaired(this, host.fingerprint) -> " · paired"
            else -> " · new: pair on connect"
        }
        tiles.addView(hostTile("wi-fi", host.name, host.address + paired, host.address, host.port, host.name),
            tiles.childCount - 2)
        // Not in the Play build: there, Play updates the app.
        if (BuildConfig.SELF_UPDATE && host.appVersion > installedVersion() && host.appVersion > offeredUpdate) {
            offeredUpdate = host.appVersion
            val version = host.appVersionName.ifEmpty { "a newer version" }
            updateButton.text = "Update available: $version from ${host.name}. Tap to download it."
            updateButton.setOnClickListener {
                // The PC serves a download page; the browser downloads the APK and Android installs it.
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("http://${host.address}:${host.port}/")))
            }
            updateButton.visibility = android.view.View.VISIBLE
        }
    }

    private fun installedVersion(): Long {
        val info = packageManager.getPackageInfo(packageName, 0)
        return if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else @Suppress("DEPRECATION") info.versionCode.toLong()
    }

    override fun onScanFinished(found: Int) {
        scanTile.titleView.text = "scan again"
        scanTile.setSubtitle(when (found) {
            0 -> "No PCs found on Wi-Fi. Is Splitframe running on the PC?"
            1 -> "Found 1 PC."
            else -> "Found $found PCs."
        })
        scanTile.isEnabled = true
    }

    private fun hostTile(caption: String, title: String, subtitle: String, host: String, port: Int, name: String) =
        Metro.tile(this, caption, title, subtitle, Metro.ACCENT, Metro.ACCENT_PRESSED) { connect(host, port, name) }

    private fun connectManual() {
        val host = hostField.text.toString().trim().ifEmpty { DEFAULT_HOST }
        val port = portField.text.toString().toIntOrNull()?.takeIf { it in 1..65535 } ?: DEFAULT_PORT
        connect(host, port)
    }

    private fun connect(host: String, port: Int, name: String = host) {
        discovery.stop()
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
            .putString(KEY_HOST, host)
            .putInt(KEY_PORT, port)
            .apply()
        startActivity(Intent(this, DisplayActivity::class.java)
            .putExtra(DisplayActivity.EXTRA_HOST, host)
            .putExtra(DisplayActivity.EXTRA_PORT, port)
            .putExtra(DisplayActivity.EXTRA_NAME, name))
    }

    /** Fields fill narrow screens but stop at a readable width on big ones. */
    private fun fieldParams(): LinearLayout.LayoutParams {
        val available = resources.displayMetrics.widthPixels - dp(48)
        return LinearLayout.LayoutParams(minOf(available, dp(480)), WRAP_CONTENT)
    }

    private fun label(text: String) = TextView(this).apply {
        this.text = text
        textSize = 14f
        setTextColor(Metro.HINT)
        setPadding(0, dp(12), 0, dp(6))
    }

    private fun dp(v: Int) = Metro.dp(this, v)

    companion object {
        const val PREFS = "splitframe"
        const val KEY_HOST = "host"
        const val KEY_PORT = "port"
        const val DEFAULT_HOST = "127.0.0.1"
        const val DEFAULT_PORT = 8790
        const val EXTRA_CONNECT_USB = "connect_usb"
        const val EXTRA_PORT = "port"
    }
}
