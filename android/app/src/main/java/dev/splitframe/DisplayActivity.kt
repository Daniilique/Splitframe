package dev.splitframe

import android.app.Activity
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.os.Handler
import android.os.Looper
import android.os.Build
import android.os.Bundle
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

/** Fullscreen surface that shows the video stream from the PC. */
class DisplayActivity : LocalizedActivity(), SurfaceHolder.Callback, StreamClient.Listener {

    private lateinit var root: FrameLayout
    private lateinit var surfaceView: SurfaceView
    private lateinit var statusPanel: StatusPanel
    @Volatile private var client: StreamClient? = null
    private var videoWidth = 0
    private var videoHeight = 0

    private val keyboard = KeyboardInput { client?.sendInput(it) }
    private lateinit var keyboardSink: KeyboardSink
    private lateinit var keyBar: View
    private val modifierKeys = HashMap<KeyboardInput.Modifier, TextView>()
    private var keyboardShown = false
    private var orientationSetting = SettingsActivity.ORIENTATION_LANDSCAPE
    private var fastestRefresh = 0f // the screen's fastest refresh rate (Hz), 0 if unknown
    private var connectedPortrait: Boolean? = null // orientation the current stream was set up for
    private val restartForRotation = Runnable {
        if (wantPortrait() != connectedPortrait && surfaceView.holder.surface.isValid) {
            client?.stop()
            keyboard.releaseAll()
            startClient()
        }
    }
    private lateinit var statsView: TextView
    private lateinit var tipView: TextView
    private lateinit var keyboardButton: TextView
    private lateinit var topButtons: View // keyboardButton and Disconnect
    private val zoom = Zoom { scale, dx, dy ->
        surfaceView.scaleX = scale
        surfaceView.scaleY = scale
        surfaceView.translationX = dx
        surfaceView.translationY = dy
        if (scale > 1f && !zoomTipShown) {
            zoomTipShown = true
            showTip(getString(R.string.tip_zoom), TIP_LONG_MS)
        }
    }
    private var streaming = false // the picture is showing (no status text)
    private val statsHandler = Handler(Looper.getMainLooper())
    private val clipboardSync by lazy {
        ClipboardSync(this, { client?.clipboardReady == true }) { client?.sendClipboard(it) == true }
    }
    private val statsTick = object : Runnable {
        override fun run() {
            client?.let { statsView.text = it.stats.snapshot() }
            statsHandler.postDelayed(this, 1000)
        }
    }
    private var imeSeen = false // the on-screen keyboard actually appeared since we asked for it

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        orientationSetting = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            .getString(SettingsActivity.KEY_ORIENTATION, SettingsActivity.ORIENTATION_LANDSCAPE)!!
        requestedOrientation = when (orientationSetting) {
            SettingsActivity.ORIENTATION_PORTRAIT -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
            SettingsActivity.ORIENTATION_AUTO -> ActivityInfo.SCREEN_ORIENTATION_FULL_USER // honours rotation lock
            else -> ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        preferFastestRefresh()
        volumeControlStream = android.media.AudioManager.STREAM_MUSIC // volume keys adjust PC audio
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }

        root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        surfaceView = SurfaceView(this)
        surfaceView.holder.addCallback(this)
        surfaceView.pivotX = 0f
        surfaceView.pivotY = 0f
        root.addView(surfaceView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        Metro.loadFonts(this)
        statusPanel = StatusPanel(this)
        root.addView(statusPanel, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        // Stats overlay (not clickable, so touches pass through to the PC).
        statsView = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 12f
            typeface = Typeface.MONOSPACE
            background = Metro.rounded(context, 0xB3000000.toInt(), 10)
            setPadding(Metro.dp(context, 10), Metro.dp(context, 6), Metro.dp(context, 10), Metro.dp(context, 6))
            visibility = View.GONE
        }
        root.addView(statsView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.START).apply {
            val m = Metro.dp(this@DisplayActivity, 8)
            setMargins(m, m, m, m)
        })

        // A card at the bottom for one-off tips.
        tipView = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 15f
            typeface = Metro.regular
            background = Metro.rounded(context, 0xF2202024.toInt(), 14)
            gravity = Gravity.CENTER_VERTICAL
            val p = Metro.dp(context, 16)
            setPadding(p, Metro.dp(context, 12), p, Metro.dp(context, 12))
            visibility = View.GONE
        }
        root.addView(tipView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply {
            val m = Metro.dp(this@DisplayActivity, 16)
            setMargins(m, m, m, m + Metro.dp(this@DisplayActivity, 8))
        })

        // Keyboard and Disconnect: shown for a moment once the picture appears, and whenever the system bars
        // are swiped in. Not permanently, since they would cover part of the PC's screen. While connecting,
        // only Disconnect.
        fun topButton(label: String, onClick: () -> Unit) = TextView(this).apply {
            text = label
            textSize = 15f
            typeface = Metro.medium
            setTextColor(Color.WHITE)
            background = Metro.pressable(context, 0xF0202024.toInt(), Metro.ACCENT, 24)
            gravity = Gravity.CENTER
            minHeight = Metro.dp(context, 48)
            setPadding(Metro.dp(context, 18), 0, Metro.dp(context, 20), 0)
            setOnClickListener { onClick() }
        }
        keyboardButton = topButton(getString(R.string.keyboard)) {
            hideTopButtons.run()
            setKeyboardShown(true)
        }.apply {
            setCompoundDrawablesRelative(getDrawable(R.drawable.ic_keyboard)?.mutate()?.apply {
                setTint(Color.WHITE)
                val size = Metro.dp(this@DisplayActivity, 20)
                setBounds(0, 0, size, size)
            }, null, null, null)
            compoundDrawablePadding = Metro.dp(context, 8)
        }
        topButtons = LinearLayout(this).apply {
            addView(keyboardButton)
            addView(topButton("✕  " + getString(R.string.disconnect)) { disconnect() },
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                    .apply { marginStart = Metro.dp(context, 8) })
        }
        root.addView(topButtons, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.END).apply {
            val m = Metro.dp(this@DisplayActivity, 16)
            setMargins(m, Metro.dp(this@DisplayActivity, 40), m, m) // below the status bar when it's swiped in
        })

        // Touches anywhere (including the black bars) control the PC's mouse.
        val penAsMouse = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            .getString(SettingsActivity.KEY_PEN, SettingsActivity.PEN_INK) == SettingsActivity.PEN_MOUSE
        val touch = TouchMouse(surfaceView, zoom, { client?.sendInput(it) }, penAsMouse)
        touch.onTwoFingerHold = {
            root.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            toggleKeyboard()
        }
        root.setOnTouchListener(touch)
        root.setOnHoverListener(touch) // stylus hover

        // Keyboard: an invisible view takes on-screen keyboard input; the key bar adds keys
        // phone keyboards lack.
        keyboardSink = KeyboardSink(this, keyboard).apply {
            keyboardOpen = { keyboardShown }
            closeKeyboard = { setKeyboardShown(false) }
        }
        root.addView(keyboardSink, FrameLayout.LayoutParams(1, 1))
        keyBar = buildKeyBar()
        keyBar.visibility = View.GONE
        root.addView(keyBar, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL))
        keyboard.onModifiersChanged = { active ->
            for ((m, v) in modifierKeys) v.isSelected = m in active
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Hide the key bar when the on-screen keyboard is dismissed with its own button.
            root.setOnApplyWindowInsetsListener { v, insets ->
                // (isVisible(systemBars()) needs every bar; a swipe may show only one of them.)
                if (insets.isVisible(WindowInsets.Type.statusBars()) ||
                    insets.isVisible(WindowInsets.Type.navigationBars())) showTopButtons()
                val imeVisible = insets.isVisible(WindowInsets.Type.ime())
                if (keyboardShown && imeVisible) imeSeen = true
                if (keyboardShown && imeSeen && !imeVisible) setKeyboardShown(false)
                v.onApplyWindowInsets(insets)
            }
        }

        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            @Suppress("DEPRECATION")
            window.decorView.setOnSystemUiVisibilityChangeListener { flags ->
                if (flags and View.SYSTEM_UI_FLAG_FULLSCREEN == 0) showTopButtons()
            }
        }

        root.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            applyAspectRatio()
            zoom.place(root.width, root.height, surfaceView.left, surfaceView.top, surfaceView.width, surfaceView.height)
        }
        setContentView(root)
        hideSystemUi()
    }

    override fun onResume() {
        super.onResume()
        val show = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            .getBoolean(SettingsActivity.KEY_STATS, false)
        statsView.visibility = if (show) View.VISIBLE else View.GONE
        if (show) {
            statsView.text = "stats: waiting for video…"
            statsHandler.postDelayed(statsTick, 1000)
        }
    }

    override fun onPause() {
        super.onPause()
        statsHandler.removeCallbacks(statsTick)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) hideSystemUi() else keyboard.releaseAll() // don't leave keys held on the PC
        // Back from another app, where something may have been copied. A moment later: Android may not let
        // this app read the clipboard yet at the very moment it gets the focus.
        if (hasFocus) statsHandler.postDelayed({ if (hasWindowFocus()) clipboardSync.check() }, 200)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        // Back and volume stay with the tablet; everything else goes to the PC.
        if (event.keyCode != KeyEvent.KEYCODE_BACK && keyboard.onKeyEvent(event)) return true
        return super.dispatchKeyEvent(event)
    }

    private fun toggleKeyboard() = setKeyboardShown(!keyboardShown)

    private fun setKeyboardShown(show: Boolean) {
        keyboardShown = show
        if (show) keyboardButton.visibility = View.GONE // the key bar has a button to close it
        imeSeen = false
        keyBar.visibility = if (show) View.VISIBLE else View.GONE
        val imm = getSystemService(InputMethodManager::class.java)
        if (show) {
            keyboardSink.requestFocus()
            imm.showSoftInput(keyboardSink, 0)
        } else {
            imm.hideSoftInputFromWindow(keyboardSink.windowToken, 0)
            keyboard.releaseAll()
        }
    }

    private fun buildKeyBar(): View {
        val gap = Metro.dp(this, 2)
        val row = LinearLayout(this).apply { setPadding(gap, gap, gap, gap) }
        // Rounded keys; a held modifier is filled with the accent color.
        fun key(label: String, onClick: () -> Unit) = TextView(this).apply {
            text = label
            textSize = 16f
            typeface = Metro.regular
            setTextColor(Color.WHITE)
            background = android.graphics.drawable.StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), Metro.rounded(context, Metro.ACCENT_PRESSED, 10))
                addState(intArrayOf(android.R.attr.state_selected), Metro.rounded(context, Metro.ACCENT, 10))
                addState(intArrayOf(), Metro.rounded(context, KEY_BG, 10))
            }
            gravity = Gravity.CENTER
            minWidth = Metro.dp(context, 56)
            minHeight = Metro.dp(context, 48)
            setPadding(Metro.dp(context, 12), 0, Metro.dp(context, 12), 0)
            setOnClickListener { onClick() }
            row.addView(this, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(gap, 0, gap, 0) })
        }
        key("Esc") { keyboard.tap(KeyboardInput.VK_ESCAPE, false) }
        key("Tab") { keyboard.tap(KeyboardInput.VK_TAB, false) }
        for (m in KeyboardInput.Modifier.values()) {
            val label = m.name.lowercase().replaceFirstChar { it.uppercase() }
            modifierKeys[m] = key(label) { keyboard.toggleModifier(m) }
        }
        key("←") { keyboard.tap(KeyboardInput.VK_LEFT, true) }
        key("↑") { keyboard.tap(KeyboardInput.VK_UP, true) }
        key("↓") { keyboard.tap(KeyboardInput.VK_DOWN, true) }
        key("→") { keyboard.tap(KeyboardInput.VK_RIGHT, true) }
        key("Del") { keyboard.tap(KeyboardInput.VK_DELETE, true) }
        key("✕") { setKeyboardShown(false) }.contentDescription = getString(R.string.hide_keyboard)
        key(getString(R.string.disconnect)) { disconnect() }
        return HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            addView(row)
        }
    }

    override fun surfaceCreated(holder: SurfaceHolder) = startClient()

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        // Auto-rotate: once the tablet settles in a new orientation, reconnect so the PC switches
        // the virtual monitor between landscape and portrait.
        statsHandler.removeCallbacks(restartForRotation)
        if (connectedPortrait != null && wantPortrait() != connectedPortrait) {
            statsHandler.postDelayed(restartForRotation, ROTATE_SETTLE_MS)
        }
    }

    private fun wantPortrait() = when {
        // Auto-rotate, or Android ignoring the fixed orientation (large screens on Android 16+): follow the tablet.
        orientationSetting == SettingsActivity.ORIENTATION_AUTO || SettingsActivity.orientationFollowsTablet(this) ->
            resources.configuration.orientation == Configuration.ORIENTATION_PORTRAIT
        else -> orientationSetting == SettingsActivity.ORIENTATION_PORTRAIT
    }

    private fun startClient() {
        val host = intent.getStringExtra(EXTRA_HOST) ?: MainActivity.DEFAULT_HOST
        val port = intent.getIntExtra(EXTRA_PORT, MainActivity.DEFAULT_PORT)
        val name = intent.getStringExtra(EXTRA_NAME) ?: host
        val portrait = wantPortrait()
        connectedPortrait = portrait
        val (long, short) = screenSize()
        val size = if (portrait) DecoderSize.forScreen(short, long) else DecoderSize.forScreen(long, short)
        val (w, h) = size.width to size.height
        val hello = JSONObject()
            .put("width", w)
            .put("height", h)
            .put("dpi", resources.displayMetrics.densityDpi)
            .put("name", "${Build.MANUFACTURER} ${Build.MODEL}")
            .apply {
                // Stream settings from SettingsActivity (0 = let the PC decide).
                val prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                put("audio", prefs.getBoolean(SettingsActivity.KEY_AUDIO, true))
                put("clipboard", prefs.getBoolean(SettingsActivity.KEY_CLIPBOARD, true))
                put("fps", prefs.getInt(SettingsActivity.KEY_FPS, 0))
                put("bitrate", prefs.getInt(SettingsActivity.KEY_BITRATE_MBPS, 0) * 1_000_000)
                // With the frame rate on auto, the PC streams no faster than this screen shows, than this tablet
                // decoded at this size last time it couldn't keep up, or than its decoder says it can.
                if (fastestRefresh > 0) put("refresh", fastestRefresh.toDouble())
                listOf(StreamClient.rememberedDecodeFps(this@DisplayActivity, w, h), size.maxFps)
                    .filter { it > 0 }.minOrNull()?.let { put("max_fps", it) }
            }
        client = StreamClient(Language.wrap(applicationContext), host, name, port, surfaceView.holder.surface, w, h, hello, this)
            .also { it.start() }
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {}

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        statsHandler.removeCallbacks(restartForRotation)
        connectedPortrait = null
        clipboardSync.stop()
        client?.stop()
        client = null
    }

    // StreamClient.Listener: called from background threads.

    override fun onStatus(status: StreamClient.Status?) = runOnUiThread {
        statusPanel.show(status)
        streaming = status == null
        if (streaming) Unlock.streamStarted(this)
        showTopButtons()
        if (status == null && !keyboardTipShown) {
            keyboardTipShown = true
            showTip(getString(R.string.tip_gestures))
        }
    }

    private val hideTopButtons = Runnable {
        if (streaming) {
            topButtons.visibility = View.GONE
            hideSystemUi() // the swipe that showed the buttons also showed the system bars
        }
    }

    /** Shows the buttons at the top: for good while connecting, for a few seconds while streaming. */
    private fun showTopButtons() {
        keyboardButton.visibility = if (streaming && !keyboardShown) View.VISIBLE else View.GONE
        topButtons.visibility = View.VISIBLE
        statsHandler.removeCallbacks(hideTopButtons)
        if (streaming) statsHandler.postDelayed(hideTopButtons, TOP_BUTTONS_MS)
    }

    private fun disconnect() {
        keyboard.releaseAll()
        finish() // like Back: the stream stops when the surface goes away
    }

    private val hideTip = Runnable { tipView.visibility = View.GONE }

    private fun showTip(text: String, durationMs: Long = TIP_MS) {
        tipView.text = text
        tipView.visibility = View.VISIBLE
        statsHandler.removeCallbacks(hideTip)
        statsHandler.postDelayed(hideTip, durationMs)
    }

    private var behindTipShown = false

    override fun onClipboardReady() = runOnUiThread {
        clipboardSync.start()
        clipboardSync.check() // copied in another app just before connecting
    }

    override fun onClipboard(text: String) = runOnUiThread { clipboardSync.fromPc(text) }

    override fun onNetworkBehind() = runOnUiThread {
        if (behindTipShown) return@runOnUiThread
        behindTipShown = true
        val fixed = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
            .getInt(SettingsActivity.KEY_BITRATE_MBPS, 0) > 0
        showTip(getString(if (fixed) R.string.tip_behind_fixed else R.string.tip_behind), TIP_LONG_MS)
    }

    /**
     * On a 90 or 120 Hz screen, ask for its fastest refresh rate (at the same resolution): a new frame
     * then waits less for the screen to show it. Android otherwise often runs apps at 60 Hz.
     */
    private fun preferFastestRefresh() {
        val display = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display
            else @Suppress("DEPRECATION") windowManager.defaultDisplay
        display ?: return
        val current = display.mode
        val fastest = display.supportedModes
            .filter { it.physicalWidth == current.physicalWidth && it.physicalHeight == current.physicalHeight }
            .maxByOrNull { it.refreshRate } ?: return
        fastestRefresh = fastest.refreshRate
        if (fastest.refreshRate > current.refreshRate + 1) {
            window.attributes = window.attributes.apply { preferredDisplayModeId = fastest.modeId }
        }
    }

    override fun onVideoSize(width: Int, height: Int) = runOnUiThread {
        videoWidth = width
        videoHeight = height
        applyAspectRatio()
    }

    /** Letterbox the surface so the PC desktop keeps its aspect ratio. */
    private fun applyAspectRatio() {
        val rw = root.width
        val rh = root.height
        if (rw == 0 || rh == 0 || videoWidth == 0 || videoHeight == 0) return
        val scale = minOf(rw.toFloat() / videoWidth, rh.toFloat() / videoHeight)
        val w = (videoWidth * scale).toInt()
        val h = (videoHeight * scale).toInt()
        val lp = surfaceView.layoutParams as FrameLayout.LayoutParams
        if (lp.width != w || lp.height != h) {
            surfaceView.layoutParams = FrameLayout.LayoutParams(w, h, Gravity.CENTER)
        }
    }

    /** Physical screen resolution, reported as (long side, short side). */
    private fun screenSize(): Pair<Int, Int> {
        val w: Int
        val h: Int
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val b = windowManager.maximumWindowMetrics.bounds
            w = b.width(); h = b.height()
        } else {
            val m = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(m)
            w = m.widthPixels; h = m.heightPixels
        }
        return Pair(maxOf(w, h), minOf(w, h))
    }

    private fun hideSystemUi() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let {
                it.hide(WindowInsets.Type.systemBars())
                // Not the transient behavior: a swipe shows the bars for real, so the insets listener
                // hears about it and shows the disconnect button; hideTopButtons hides them again.
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_DEFAULT
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_IMMERSIVE // not sticky: see above
                or View.SYSTEM_UI_FLAG_FULLSCREEN
                or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN)
        }
    }

    companion object {
        const val EXTRA_HOST = "host"
        const val EXTRA_PORT = "port"
        const val EXTRA_NAME = "name"
        private const val KEY_BG = 0xE6262626.toInt()
        private const val TIP_MS = 4000L
        private const val TIP_LONG_MS = 8000L
        private const val TOP_BUTTONS_MS = 4000L
        private const val ROTATE_SETTLE_MS = 800L
        private var keyboardTipShown = false // once per app launch
        private var zoomTipShown = false
    }
}
