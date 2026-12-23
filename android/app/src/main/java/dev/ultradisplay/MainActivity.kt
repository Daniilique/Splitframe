package dev.ultradisplay

import android.app.Activity
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Connection screen: pick a PC found on Wi-Fi, USB, or type an address, then open the display. */
class MainActivity : Activity(), HostDiscovery.Listener {

    private lateinit var hostField: EditText
    private lateinit var portField: EditText
    private lateinit var settingsSummary: TextView
    private lateinit var hostList: LinearLayout
    private lateinit var scanStatus: TextView
    private lateinit var scanButton: Button
    private lateinit var updateButton: Button
    private lateinit var discovery: HostDiscovery
    private var offeredUpdate = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        discovery = HostDiscovery(this)
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val pad = dp(24)

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            gravity = Gravity.CENTER_HORIZONTAL
        }

        column.addView(TextView(this).apply {
            text = "UltraDisplay"
            textSize = 28f
            typeface = Typeface.DEFAULT_BOLD
        })
        column.addView(TextView(this).apply {
            text = "Use this tablet as a second monitor for your Windows PC."
            setPadding(0, dp(4), 0, dp(16))
        })
        // Shown when a PC on Wi-Fi hands out a newer version of this app.
        updateButton = Button(this).apply {
            isAllCaps = false
            visibility = android.view.View.GONE
        }
        column.addView(updateButton, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Found PCs
        column.addView(heading("Connect"))
        hostList = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(hostList, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        val scanRow = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        scanStatus = TextView(this).apply { alpha = 0.7f }
        scanRow.addView(scanStatus, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        scanButton = Button(this).apply {
            text = "Scan again"
            setOnClickListener { startScan() }
        }
        scanRow.addView(scanButton)
        column.addView(scanRow, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Settings
        column.addView(heading("Stream"))
        val settingsRow = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        settingsSummary = TextView(this).apply { alpha = 0.7f }
        settingsRow.addView(settingsSummary, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        settingsRow.addView(Button(this).apply {
            text = "Settings"
            setOnClickListener { startActivity(Intent(this@MainActivity, SettingsActivity::class.java)) }
        })
        column.addView(settingsRow, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        // --- Manual address
        column.addView(heading("Manual address"))
        column.addView(label("Host address"))
        hostField = EditText(this).apply {
            setText(prefs.getString(KEY_HOST, DEFAULT_HOST))
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            isSingleLine = true
        }
        column.addView(hostField, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        column.addView(label("Port"))
        portField = EditText(this).apply {
            setText(prefs.getInt(KEY_PORT, DEFAULT_PORT).toString())
            inputType = InputType.TYPE_CLASS_NUMBER
            isSingleLine = true
        }
        column.addView(portField, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        column.addView(Button(this).apply {
            text = "Connect"
            setOnClickListener { connectManual() }
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(16) })

        column.addView(TextView(this).apply {
            text = "Wi-Fi: PCs running UltraDisplay on the same network appear above. If yours " +
                "doesn't, type the address UltraDisplay shows on the PC.\n\n" +
                "USB: turn on USB debugging (Settings > Developer options) and plug in the cable; " +
                "the PC takes care of the rest.\n\n" +
                "Press Back to disconnect."
            setPadding(0, dp(24), 0, 0)
            alpha = 0.7f
        })

        setContentView(ScrollView(this).apply { addView(column) })

        // The PC's host opens the app like this right after installing it over USB: connect straight away.
        if (savedInstanceState == null && intent.getBooleanExtra(EXTRA_CONNECT_USB, false)) {
            val port = intent.getIntExtra(EXTRA_PORT, DEFAULT_PORT)
            intent.removeExtra(EXTRA_CONNECT_USB)
            connect(DEFAULT_HOST, port)
        }
    }

    override fun onResume() {
        super.onResume()
        settingsSummary.text = SettingsActivity.summary(this)
        startScan()
    }

    override fun onPause() {
        super.onPause()
        discovery.stop()
    }

    private fun startScan() {
        hostList.removeAllViews()
        hostList.addView(hostButton("USB cable", "127.0.0.1", DEFAULT_PORT))
        scanStatus.text = "Searching for PCs on Wi-Fi…"
        scanButton.isEnabled = false
        discovery.scan(this)
    }

    override fun onHostFound(host: HostDiscovery.Host) {
        hostList.addView(hostButton("${host.name}  (${host.address})", host.address, host.port))
        if (host.appVersion > installedVersion() && host.appVersion > offeredUpdate) {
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
        scanStatus.text = when (found) {
            0 -> "No PCs found on Wi-Fi. Is the host program running?"
            1 -> "Found 1 PC."
            else -> "Found $found PCs."
        }
        scanButton.isEnabled = true
    }

    private fun hostButton(title: String, host: String, port: Int) = Button(this).apply {
        text = title
        isAllCaps = false
        setOnClickListener { connect(host, port) }
    }

    private fun connectManual() {
        val host = hostField.text.toString().trim().ifEmpty { DEFAULT_HOST }
        val port = portField.text.toString().toIntOrNull()?.takeIf { it in 1..65535 } ?: DEFAULT_PORT
        connect(host, port)
    }

    private fun connect(host: String, port: Int) {
        discovery.stop()
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
            .putString(KEY_HOST, host)
            .putInt(KEY_PORT, port)
            .apply()
        startActivity(Intent(this, DisplayActivity::class.java)
            .putExtra(DisplayActivity.EXTRA_HOST, host)
            .putExtra(DisplayActivity.EXTRA_PORT, port))
    }

    private fun heading(text: String) = TextView(this).apply {
        this.text = text
        textSize = 18f
        typeface = Typeface.DEFAULT_BOLD
        setPadding(0, dp(16), 0, dp(4))
    }

    private fun label(text: String) = TextView(this).apply {
        this.text = text
        setPadding(0, dp(8), 0, 0)
        alpha = 0.7f
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    companion object {
        const val PREFS = "ultradisplay"
        const val KEY_HOST = "host"
        const val KEY_PORT = "port"
        const val DEFAULT_HOST = "127.0.0.1"
        const val DEFAULT_PORT = 8790
        const val EXTRA_CONNECT_USB = "connect_usb"
        const val EXTRA_PORT = "port"
    }
}
