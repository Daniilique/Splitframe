package dev.splitframe

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Color
import android.graphics.Rect
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/** Connection screen: pick a PC found on Wi-Fi, USB, or type an address, then open the display. */
class MainActivity : Activity(), HostDiscovery.Listener {

    private lateinit var hostField: EditText
    private lateinit var portField: EditText
    private lateinit var addressForm: View
    private lateinit var hostList: LinearLayout
    private lateinit var scanButton: TextView
    private lateinit var summaryView: TextView
    private lateinit var updateButton: TextView
    private lateinit var trialCard: LinearLayout
    private lateinit var discovery: HostDiscovery
    private var offeredUpdate = 0L
    private var found = 0
    private lateinit var updater: AppUpdater
    private var appliedTheme = Metro.THEME_DARK

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        appliedTheme = Metro.theme(this)
        discovery = HostDiscovery(this)
        updater = AppUpdater(this) { text -> updateButton.text = text }
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val device = SettingsActivity.deviceNoun(this)

        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        column.addView(Metro.appBar(this) { openSettings() })

        // Shown when a PC on Wi-Fi hands out a newer version of this app.
        updateButton = TextView(this).apply {
            textSize = 15f
            setTextColor(Color.WHITE)
            background = Metro.pressable(context, Metro.ACCENT, Metro.ACCENT_PRESSED, 14)
            minHeight = dp(48)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
            isClickable = true
            isFocusable = true
            visibility = View.GONE
        }
        column.addView(updateButton, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(16) })

        // The trial, until the app is bought (only in the app from Google Play).
        trialCard = Metro.stack(this)
        column.addView(trialCard, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))

        column.addView(Metro.pageTitle(this, "Connect", "Pick a PC or Mac to use this $device as its second screen."))

        // --- PCs found on Wi-Fi: one card each.
        scanButton = Metro.textButton(this, "Scan again") { startScan() }
        hostList = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val wifiPart = Metro.stack(this,
            Metro.sectionLabel(this, "On your Wi-Fi", scanButton).apply { setPadding(0, dp(24), 0, dp(4)) },
            hostList)

        // --- USB, or an address typed by hand (the form opens under its row).
        val otherPart = Metro.stack(this, Metro.sectionLabel(this, "Other ways").apply {
            if (Metro.wide(context)) { // level with "On your Wi-Fi" and its button, beside it
                setPadding(0, dp(24), 0, dp(4))
                minimumHeight = dp(24 + 44 + 4)
            }
        })
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(4), dp(16), dp(16))
            visibility = View.GONE
        }
        hostField = Metro.field(this).apply {
            id = HOST_FIELD_ID // with an id, Android keeps what was typed when the screen turns
            setText(prefs.getString(KEY_HOST, DEFAULT_HOST))
            hint = "192.168.1.20"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        portField = Metro.field(this).apply {
            id = PORT_FIELD_ID
            setText(prefs.getInt(KEY_PORT, DEFAULT_PORT).toString())
            inputType = InputType.TYPE_CLASS_NUMBER
        }
        form.addView(LinearLayout(this).apply {
            addView(labeled("PC address", hostField), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(labeled("Port", portField), LinearLayout.LayoutParams(dp(96), WRAP_CONTENT).apply { marginStart = dp(10) })
        })
        form.addView(Metro.primaryButton(this, "Connect") { connectManual() },
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(14) })
        form.addView(Metro.hint(this, "Splitframe on the PC shows its address on its status page.").apply {
            setPadding(0, dp(10), 0, 0)
        })
        val usbRow = Metro.row(this, "USB cable", "Plug in with USB debugging on", R.drawable.ic_usb, chevron()) {
            connect(DEFAULT_HOST, DEFAULT_PORT, "this PC")
        }
        val addressRow = Metro.row(this, "Enter an address", "If your PC isn't listed", R.drawable.ic_keyboard, chevron()) {
            form.visibility = if (form.visibility == View.VISIBLE) View.GONE else View.VISIBLE
            if (form.visibility == View.VISIBLE) hostField.requestFocus()
        }
        otherPart.addView(Metro.group(this, listOf(usbRow, addressRow)).apply { addView(form) },
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        addressForm = form
        if (savedInstanceState?.getBoolean(STATE_FORM_OPEN) == true) form.visibility = View.VISIBLE

        // --- The stream settings in one line, with a way to change them.
        summaryView = Metro.text(this, "", 14f)
        otherPart.addView(LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            background = Metro.rounded(context, Color.TRANSPARENT, 14, (Metro.HINT and 0x00FFFFFF) or 0x66000000, dash = 4)
            setPadding(dp(16), dp(8), dp(4), dp(8))
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                addView(Metro.text(context, "STREAM", 12f, Metro.HINT, Metro.medium).apply { letterSpacing = 0.12f })
                addView(summaryView)
            }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(Metro.textButton(context, "Change") { openSettings() })
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(28) })

        // --- What touches do while connected.
        val gesturePart = Metro.stack(this, Metro.sectionLabel(this, "Touch gestures"), gestures())

        // --- The download page of the computer program. Beside the gestures it's in view without scrolling.
        val pageButton = Metro.secondaryButton(this, "Get Splitframe for your computer", COMPUTER_PAGE) { openComputerPage(this) }

        // Side by side on wide screens (a tablet held sideways), else one under the other.
        if (Metro.wide(this)) {
            wifiPart.addView(gesturePart, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            otherPart.addView(pageButton, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(28) })
            column.addView(Metro.columns(this, wifiPart, otherPart, 1.25f, 1f),
                LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        } else {
            column.addView(wifiPart, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            column.addView(otherPart, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            column.addView(gesturePart, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            column.addView(pageButton, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(28) })
        }

        val page = Metro.screen(this, column, SCROLL_ID)
        setContentView(page)
        // When the keyboard opens, show the whole address form, not only the field being typed in.
        page.findViewById<View>(SCROLL_ID).addOnLayoutChangeListener { scroll, _, top, _, bottom, _, oldTop, _, oldBottom ->
            if (bottom - top < oldBottom - oldTop && form.hasFocus()) {
                scroll.post { form.requestRectangleOnScreen(Rect(0, 0, form.width, form.height)) }
            }
        }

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
        summaryView.text = SettingsActivity.summary(this)
        Unlock.onChange = { showTrial() }
        Unlock.refresh(this)
        showTrial()
        startScan()
    }

    override fun onPause() {
        super.onPause()
        Unlock.onChange = null
        discovery.stop()
    }

    private fun openSettings() = startActivity(Intent(this, SettingsActivity::class.java))

    private fun showTrial() {
        trialCard.removeAllViews()
        val status = Unlock.status(this)?.takeIf { !it.bought } ?: return
        trialCard.addView(Metro.group(this, listOf(
            Metro.row(this, status.title, status.text, trailing = chevron()) { Unlock.open(this) })),
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(16) })
    }

    private fun startScan() {
        found = 0
        hostList.removeAllViews()
        hostList.addView(message("Looking for PCs…", "PCs and Macs running Splitframe on this Wi-Fi appear here."))
        scanButton.text = "Scanning…"
        scanButton.isEnabled = false
        discovery.scan(this)
    }

    override fun onHostFound(host: HostDiscovery.Host) {
        if (found == 0) hostList.removeAllViews() // the "looking" message
        found++
        hostList.addView(hostCard(host), LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply {
            if (found > 1) topMargin = dp(10)
        })
        // Not in the Play build: there, Play updates the app.
        if (BuildConfig.SELF_UPDATE && host.appVersion > installedVersion() && host.appVersion > offeredUpdate) {
            offeredUpdate = host.appVersion
            val version = host.appVersionName.ifEmpty { "a newer version" }
            updateButton.text = "Update available: $version from ${host.name}. Tap to install it."
            // The app downloads it and checks that it's signed like itself before installing (AppUpdater).
            updateButton.setOnClickListener { updater.start(host.address, host.port) }
            updateButton.visibility = View.VISIBLE
        }
    }

    private fun installedVersion() = AppUpdater.versionCode(packageManager.getPackageInfo(packageName, 0))

    override fun onDestroy() {
        updater.close()
        super.onDestroy()
    }

    override fun onScanFinished(found: Int) {
        scanButton.text = "Scan again"
        scanButton.isEnabled = true
        if (this.found == 0) {
            hostList.removeAllViews()
            // Never paired: the computer probably doesn't have Splitframe yet.
            hostList.addView(if (Pairing.pairedNames(this).isEmpty()) getComputerProgram() else message("No PCs found",
                "Is Splitframe running on the PC or Mac, on the same Wi-Fi? You can also connect with USB below."))
        }
    }

    /** A PC found on Wi-Fi: its name, whether it's paired, and a Connect button. */
    private fun hostCard(host: HostDiscovery.Host): View {
        val paired = Pairing.isPaired(this, host.fingerprint)
        val status = when {
            host.fingerprint == null -> host.address // an older Splitframe on the PC
            paired -> "Paired · ${host.address}"
            else -> "New: pairs when you connect · ${host.address}"
        }
        val beside = Metro.large(this) // room for the button beside the name
        return Metro.card(this).apply {
            setPadding(dp(16), dp(16), dp(16), dp(16))
            val top = LinearLayout(context).apply {
                gravity = Gravity.CENTER_VERTICAL
                addView(Metro.iconBox(context, R.drawable.ic_monitor))
                addView(LinearLayout(context).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(14), 0, 0, 0)
                    addView(Metro.text(context, host.name, 17f, Metro.INK, Metro.medium))
                    addView(LinearLayout(context).apply {
                        gravity = Gravity.CENTER_VERTICAL
                        setPadding(0, dp(4), 0, 0)
                        if (paired) addView(Metro.dot(context, Metro.OK))
                        addView(Metro.text(context, status, 13f, Metro.HINT))
                    })
                }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            }
            addView(top)
            val button = Metro.primaryButton(context, "Connect") { connect(host.address, host.port, host.name) }.apply {
                contentDescription = "Connect to ${host.name}"
            }
            if (beside) {
                top.addView(button, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { marginStart = dp(16) })
                button.minWidth = dp(132)
            } else {
                addView(button, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(16) })
            }
        }
    }

    /** A card saying where to get Splitframe for the computer. */
    private fun getComputerProgram(): View = Metro.card(this).apply {
        setPadding(dp(16), dp(16), dp(16), dp(16))
        addView(Metro.text(context, "First, get Splitframe on your computer", 17f, Metro.INK, Metro.medium))
        addView(Metro.hint(context, "It's free for Windows, Mac and Linux. On the computer, open this page:").apply {
            setPadding(0, dp(4), 0, 0)
        })
        addView(Metro.text(context, COMPUTER_PAGE, 20f, Metro.INK, Metro.display(context, 600)).apply {
            setPadding(0, dp(12), 0, dp(14))
        })
        addView(Metro.primaryButton(context, "Send the link to my computer") { sendComputerPage(this@MainActivity) },
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        addView(Metro.hint(context, "Already installed? Check that it's running, and on the same Wi-Fi. You can also connect with USB.").apply {
            setPadding(0, dp(12), 0, 0)
        })
    }

    /** A card with a short message in place of PCs: while searching, or when none were found. */
    private fun message(title: String, text: String): View = Metro.card(this).apply {
        setPadding(dp(16), dp(16), dp(16), dp(16))
        addView(Metro.text(context, title, 15f, Metro.INK, Metro.medium))
        addView(Metro.hint(context, text).apply { setPadding(0, dp(4), 0, 0) })
    }

    /** A card listing every gesture (TouchMouse, StylusPen) and what it does on the PC. */
    private fun gestures(): View = Metro.card(this).apply {
        setPadding(dp(16), dp(10), dp(16), dp(10))
        for ((gesture, result) in GESTURES) addView(LinearLayout(context).apply {
            setPadding(0, dp(6), 0, dp(6))
            addView(Metro.text(context, gesture, 14f, Metro.INK), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1.3f))
            addView(Metro.text(context, result, 14f, Metro.HINT).apply { gravity = Gravity.END },
                LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = dp(12) })
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
    }

    private fun chevron() = Metro.icon(this, R.drawable.ic_chevron, Metro.HINT, 18)

    private fun labeled(label: String, field: EditText) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        addView(Metro.text(context, label, 13f, Metro.HINT).apply { setPadding(0, 0, 0, dp(6)) })
        addView(field, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        field.contentDescription = label
    }

    private fun connectManual() {
        val host = hostField.text.toString().trim().ifEmpty { DEFAULT_HOST }
        val port = portField.text.toString().toIntOrNull()?.takeIf { it in 1..65535 } ?: DEFAULT_PORT
        connect(host, port)
    }

    private fun connect(host: String, port: Int, name: String = host) {
        if (!Unlock.mayConnect(this)) {
            Unlock.open(this)
            return
        }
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

    private fun dp(v: Int) = Metro.dp(this, v)

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_FORM_OPEN, addressForm.visibility == View.VISIBLE)
    }

    companion object {
        private const val HOST_FIELD_ID = 0x5c021
        private const val PORT_FIELD_ID = 0x5c022
        private const val SCROLL_ID = 0x5c023
        private val GESTURES = listOf(
            "Tap" to "Click",
            "Tap twice" to "Double-click",
            "Drag" to "Move or select",
            "Press and hold" to "Right-click",
            "Tap with two fingers" to "Right-click",
            "Drag with two fingers" to "Scroll",
            "Tap with three fingers" to "Keyboard on or off",
            "Pen with its button held" to "Right-click",
            "Swipe in from the top edge" to "Show Disconnect",
            "Back" to "Disconnect",
        )
        private const val STATE_FORM_OPEN = "address_form_open"
        /** Where to download the program for the computer. (Its source: Daniilique/Daniilique.github.io) */
        const val COMPUTER_PAGE = "daniilique.github.io"

        /** Opens Android's share menu with the page's link, to send it to the computer by mail or chat. */
        fun sendComputerPage(activity: Activity) = activity.startActivity(Intent.createChooser(
            Intent(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_SUBJECT, "Splitframe for your computer")
                .putExtra(Intent.EXTRA_TEXT, "https://$COMPUTER_PAGE"), null))

        /** Opens the page in the browser. Without a browser, the link can still be sent. */
        fun openComputerPage(activity: Activity) = try {
            activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://$COMPUTER_PAGE")))
        } catch (e: ActivityNotFoundException) {
            sendComputerPage(activity)
        }

        const val PREFS = "splitframe"
        const val KEY_HOST = "host"
        const val KEY_PORT = "port"
        const val DEFAULT_HOST = "127.0.0.1"
        const val DEFAULT_PORT = 8790
        const val EXTRA_CONNECT_USB = "connect_usb"
        const val EXTRA_PORT = "port"
    }
}
