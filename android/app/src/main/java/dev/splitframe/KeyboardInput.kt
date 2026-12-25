package dev.splitframe

import android.content.Context
import android.text.InputType
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import java.nio.ByteBuffer

/**
 * Sends keyboard input to the PC.
 *
 *  - Hardware keyboards: every key down/up is forwarded as a Windows virtual key, so shortcuts,
 *    held keys and games work. (Set the tablet's physical keyboard layout to English (US) and let
 *    Windows apply its own layout.)
 *  - On-screen keyboard / key bar: text is typed as Unicode, independent of the PC's layout.
 *    Sticky modifiers ([toggleModifier]) apply to the next key or character, then release.
 *
 * Messages (5 bytes):
 *   5 KEY  u16 vk, u8 down, u8 flags (bit0 extended)
 *   6 CHAR u16 UTF-16 code unit, 2 bytes padding
 */
class KeyboardInput(private val send: (ByteArray) -> Unit) {

    enum class Modifier(val vk: Int) { CTRL(0xA2), ALT(0xA4), WIN(0x5B), SHIFT(0xA0) }

    /** Called when sticky modifiers change, to update the key bar. */
    var onModifiersChanged: ((Set<Modifier>) -> Unit)? = null

    private val sticky = linkedSetOf<Modifier>()
    private val hardwareDown = HashMap<Int, Boolean>() // vk -> extended

    /** Handles a key event from the activity. Returns false for keys the tablet should keep (Back, volume). */
    fun onKeyEvent(e: KeyEvent): Boolean {
        val (vk, extended) = KeyMap.toVk(e.keyCode) ?: return false
        if (e.deviceId == KeyCharacterMap.VIRTUAL_KEYBOARD) {
            // From the on-screen keyboard (Enter, Backspace, …): treat as a tap.
            if (e.action == KeyEvent.ACTION_DOWN) tap(vk, extended)
            return true
        }
        when (e.action) {
            KeyEvent.ACTION_DOWN -> {
                key(vk, true, extended) // repeats while held are forwarded too
                hardwareDown[vk] = extended
            }
            KeyEvent.ACTION_UP -> {
                key(vk, false, extended)
                hardwareDown.remove(vk)
            }
        }
        return true
    }

    /** Types text from the on-screen keyboard. */
    fun typeText(text: CharSequence) {
        for (c in text) {
            when {
                c == '\n' -> tap(VK_RETURN, false)
                c == '\t' -> tap(VK_TAB, false)
                // With Ctrl/Alt/Win held, send real keys so shortcuts like Ctrl+C work.
                sticky.any { it != Modifier.SHIFT } && (c in 'a'..'z' || c in 'A'..'Z' || c in '0'..'9') ->
                    tap(c.uppercaseChar().code, false)
                c == ' ' -> tap(VK_SPACE, false)
                else -> {
                    send(msg(TYPE_CHAR) { putShort(c.code.toShort()); putShort(0) })
                    clearSticky()
                }
            }
        }
    }

    fun backspace(count: Int = 1) = repeat(count) { tap(VK_BACK, false) }
    fun forwardDelete(count: Int = 1) = repeat(count) { tap(VK_DELETE, true) }

    /** Presses and releases a key, wrapped in any sticky modifiers. */
    fun tap(vk: Int, extended: Boolean) {
        val mods = sticky.toList()
        for (m in mods) key(m.vk, true, m == Modifier.WIN)
        key(vk, true, extended)
        key(vk, false, extended)
        for (m in mods.asReversed()) key(m.vk, false, m == Modifier.WIN)
        clearSticky()
    }

    fun toggleModifier(m: Modifier) {
        if (!sticky.remove(m)) sticky += m
        onModifiersChanged?.invoke(sticky.toSet())
    }

    /** Releases any held hardware keys (e.g. when the app loses focus mid-shortcut). */
    fun releaseAll() {
        for ((vk, ext) in hardwareDown) key(vk, false, ext)
        hardwareDown.clear()
        clearSticky()
    }

    private fun clearSticky() {
        if (sticky.isNotEmpty()) {
            sticky.clear()
            onModifiersChanged?.invoke(emptySet())
        }
    }

    private fun key(vk: Int, down: Boolean, extended: Boolean) =
        send(msg(TYPE_KEY) {
            putShort(vk.toShort()); put(if (down) 1 else 0); put(if (extended) 1 else 0)
        })

    private inline fun msg(type: Int, body: ByteBuffer.() -> Unit): ByteArray =
        ByteBuffer.allocate(5).apply { put(type.toByte()); body() }.array()

    companion object {
        private const val TYPE_KEY = 5
        private const val TYPE_CHAR = 6
        const val VK_BACK = 0x08
        const val VK_TAB = 0x09
        const val VK_RETURN = 0x0D
        const val VK_ESCAPE = 0x1B
        const val VK_SPACE = 0x20
        const val VK_LEFT = 0x25
        const val VK_UP = 0x26
        const val VK_RIGHT = 0x27
        const val VK_DOWN = 0x28
        const val VK_DELETE = 0x2E
    }
}

/**
 * Invisible view that receives the on-screen keyboard's input. Uses a "visible password" input
 * type so keyboards commit characters directly instead of composing words, and still copes with
 * keyboards that compose anyway (by retyping the difference).
 */
class KeyboardSink(context: Context, private val keyboard: KeyboardInput) : View(context) {

    /** Whether the keyboard (and key bar) is open, and how to close both: set by the activity. */
    var keyboardOpen: () -> Boolean = { false }
    var closeKeyboard: () -> Unit = {}
    private var backHeld = false

    init {
        isFocusable = true
        isFocusableInTouchMode = true
    }

    override fun onCheckIsTextEditor() = true

    /**
     * Back reaches this view before the keyboard does. Closing the keyboard here, rather than letting the
     * keyboard close itself, also hides the key bar on Android 8 to 10, which have no way to tell the app
     * that the keyboard went away. Both halves of the press are kept, so Back doesn't also disconnect.
     */
    override fun onKeyPreIme(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (event.action == KeyEvent.ACTION_DOWN && keyboardOpen()) {
                backHeld = true
                return true
            }
            if (event.action == KeyEvent.ACTION_UP && backHeld) {
                backHeld = false
                closeKeyboard()
                return true
            }
        }
        return super.onKeyPreIme(keyCode, event)
    }

    override fun onCreateInputConnection(outAttrs: EditorInfo): InputConnection {
        outAttrs.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD or
            InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        outAttrs.imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI or EditorInfo.IME_FLAG_NO_FULLSCREEN or
            EditorInfo.IME_ACTION_NONE
        return object : BaseInputConnection(this, false) {
            private var composing = ""

            /** Make the PC's text match [target] in place of the current composing text. */
            private fun replaceComposing(target: String) {
                val common = composing.commonPrefixWith(target).length
                keyboard.backspace(composing.length - common)
                keyboard.typeText(target.substring(common))
                composing = target
            }

            override fun commitText(text: CharSequence, newCursorPosition: Int): Boolean {
                replaceComposing(text.toString())
                composing = ""
                return true
            }

            override fun setComposingText(text: CharSequence, newCursorPosition: Int): Boolean {
                replaceComposing(text.toString())
                return true
            }

            override fun finishComposingText(): Boolean {
                composing = ""
                return true
            }

            override fun deleteSurroundingText(beforeLength: Int, afterLength: Int): Boolean {
                keyboard.backspace(beforeLength)
                keyboard.forwardDelete(afterLength)
                return true
            }
            // sendKeyEvent (Enter, Backspace on an empty field, …) is dispatched to the activity,
            // which hands it to KeyboardInput.onKeyEvent.
        }
    }
}

/** Android key codes -> Windows virtual-key codes (+ whether it's an "extended" key). */
object KeyMap {
    private val map = HashMap<Int, Pair<Int, Boolean>>().apply {
        for (i in 0..25) put(KeyEvent.KEYCODE_A + i, (0x41 + i) to false)
        for (i in 0..9) put(KeyEvent.KEYCODE_0 + i, (0x30 + i) to false)
        for (i in 0..9) put(KeyEvent.KEYCODE_NUMPAD_0 + i, (0x60 + i) to false)
        for (i in 0..11) put(KeyEvent.KEYCODE_F1 + i, (0x70 + i) to false)
        fun k(code: Int, vk: Int, ext: Boolean = false) = put(code, vk to ext)
        k(KeyEvent.KEYCODE_ENTER, 0x0D)
        k(KeyEvent.KEYCODE_NUMPAD_ENTER, 0x0D, true)
        k(KeyEvent.KEYCODE_ESCAPE, 0x1B)
        k(KeyEvent.KEYCODE_DEL, 0x08) // Backspace
        k(KeyEvent.KEYCODE_FORWARD_DEL, 0x2E, true)
        k(KeyEvent.KEYCODE_TAB, 0x09)
        k(KeyEvent.KEYCODE_SPACE, 0x20)
        k(KeyEvent.KEYCODE_SHIFT_LEFT, 0xA0)
        k(KeyEvent.KEYCODE_SHIFT_RIGHT, 0xA1)
        k(KeyEvent.KEYCODE_CTRL_LEFT, 0xA2)
        k(KeyEvent.KEYCODE_CTRL_RIGHT, 0xA3, true)
        k(KeyEvent.KEYCODE_ALT_LEFT, 0xA4)
        k(KeyEvent.KEYCODE_ALT_RIGHT, 0xA5, true)
        k(KeyEvent.KEYCODE_META_LEFT, 0x5B, true)
        k(KeyEvent.KEYCODE_META_RIGHT, 0x5C, true)
        k(KeyEvent.KEYCODE_MENU, 0x5D, true)
        k(KeyEvent.KEYCODE_CAPS_LOCK, 0x14)
        k(KeyEvent.KEYCODE_NUM_LOCK, 0x90)
        k(KeyEvent.KEYCODE_SCROLL_LOCK, 0x91)
        k(KeyEvent.KEYCODE_SYSRQ, 0x2C, true) // Print Screen
        k(KeyEvent.KEYCODE_BREAK, 0x13)
        k(KeyEvent.KEYCODE_DPAD_LEFT, 0x25, true)
        k(KeyEvent.KEYCODE_DPAD_UP, 0x26, true)
        k(KeyEvent.KEYCODE_DPAD_RIGHT, 0x27, true)
        k(KeyEvent.KEYCODE_DPAD_DOWN, 0x28, true)
        k(KeyEvent.KEYCODE_MOVE_HOME, 0x24, true)
        k(KeyEvent.KEYCODE_MOVE_END, 0x23, true)
        k(KeyEvent.KEYCODE_PAGE_UP, 0x21, true)
        k(KeyEvent.KEYCODE_PAGE_DOWN, 0x22, true)
        k(KeyEvent.KEYCODE_INSERT, 0x2D, true)
        k(KeyEvent.KEYCODE_GRAVE, 0xC0)
        k(KeyEvent.KEYCODE_MINUS, 0xBD)
        k(KeyEvent.KEYCODE_EQUALS, 0xBB)
        k(KeyEvent.KEYCODE_LEFT_BRACKET, 0xDB)
        k(KeyEvent.KEYCODE_RIGHT_BRACKET, 0xDD)
        k(KeyEvent.KEYCODE_BACKSLASH, 0xDC)
        k(KeyEvent.KEYCODE_SEMICOLON, 0xBA)
        k(KeyEvent.KEYCODE_APOSTROPHE, 0xDE)
        k(KeyEvent.KEYCODE_COMMA, 0xBC)
        k(KeyEvent.KEYCODE_PERIOD, 0xBE)
        k(KeyEvent.KEYCODE_SLASH, 0xBF)
        k(KeyEvent.KEYCODE_NUMPAD_DIVIDE, 0x6F, true)
        k(KeyEvent.KEYCODE_NUMPAD_MULTIPLY, 0x6A)
        k(KeyEvent.KEYCODE_NUMPAD_SUBTRACT, 0x6D)
        k(KeyEvent.KEYCODE_NUMPAD_ADD, 0x6B)
        k(KeyEvent.KEYCODE_NUMPAD_DOT, 0x6E)
    }

    fun toVk(keyCode: Int): Pair<Int, Boolean>? = map[keyCode]
}
