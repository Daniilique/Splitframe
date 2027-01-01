package dev.splitframe

import android.app.Activity
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context

/**
 * The shared clipboard on the tablet's side: text copied here goes to the PC, and the PC's goes on this
 * tablet's clipboard.
 *
 * Android lets an app read the clipboard only while it has the focus, so this checks when the stream
 * connects, when the screen gets the focus back (after copying in another app), and when the clipboard
 * changes while it has it. Each check first looks at the clip's description, which carries a timestamp and
 * doesn't count as reading it: the text is read (and Android says "Splitframe pasted from your clipboard")
 * only for a clip that hasn't been shared yet.
 *
 * [ready] says whether the PC takes the clipboard now: until then nothing is read. [send] returns false
 * when the text couldn't be sent after all: the clip is then tried again later.
 */
class ClipboardSync(
    private val activity: Activity,
    private val ready: () -> Boolean,
    private val send: (String) -> Boolean,
) :
    ClipboardManager.OnPrimaryClipChangedListener {

    private val clipboard = activity.getSystemService(ClipboardManager::class.java)
    private val prefs = activity.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE)
    private var last: String? = null // the text both sides have
    private var listening = false

    fun start() {
        if (!listening) clipboard?.addPrimaryClipChangedListener(this)
        listening = true
    }

    fun stop() {
        if (listening) clipboard?.removePrimaryClipChangedListener(this)
        listening = false
    }

    override fun onPrimaryClipChanged() = check()

    /** Sends the clip if it's new text. Call on the main thread, while the window has the focus. */
    fun check() {
        val clipboard = clipboard ?: return
        if (!ready()) return
        val description = clipboard.primaryClipDescription ?: return
        val stamp = description.timestamp
        val seen = prefs.getLong(KEY_SEEN, 0)
        if (stamp <= seen) return
        // The first time, only something copied just now: not whatever has been on the clipboard for ages.
        if (seen == 0L && System.currentTimeMillis() - stamp > FIRST_MAX_AGE_MS) return markSeen(stamp)
        // Passwords and the like, as marked by the app that copied them, stay on the tablet. On every Android
        // version: before 13 the constant isn't in the SDK, but password managers set the same key by name.
        if (description.extras?.getBoolean(IS_SENSITIVE) == true) return markSeen(stamp)
        if (!description.hasMimeType("text/*")) return markSeen(stamp)
        val clip = clipboard.primaryClip ?: return // no focus after all: try again when it's back
        val text = clip.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(activity)?.toString()
        if (text.isNullOrEmpty() || text == last || text.toByteArray().size > LIMIT_BYTES) return markSeen(stamp)
        if (send(text)) {
            last = text
            markSeen(stamp)
        }
    }

    /** Text copied on the PC. Call on the main thread. */
    fun fromPc(text: String) {
        val clipboard = clipboard ?: return
        last = text
        clipboard.setPrimaryClip(ClipData.newPlainText(activity.getString(R.string.copied_on_pc), text))
        // Not to be sent back: it's the PC's own.
        clipboard.primaryClipDescription?.let { markSeen(it.timestamp) }
    }

    private fun markSeen(stamp: Long) {
        prefs.edit().putLong(KEY_SEEN, stamp).apply()
    }

    companion object {
        private const val KEY_SEEN = "clipboard_seen" // the timestamp of the newest clip already dealt with
        private const val FIRST_MAX_AGE_MS = 2 * 60_000L
        const val LIMIT_BYTES = 1 shl 20 // the PC's limit too
        /** ClipDescription.EXTRA_IS_SENSITIVE (Android 13), by its value, so it works on older versions too. */
        private const val IS_SENSITIVE = "android.content.extra.IS_SENSITIVE"
    }
}
