package dev.splitframe

import android.app.Activity
import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.LocaleList
import java.util.Locale

/**
 * The app's own language, picked in Settings. Android 13 and later keep it themselves (it's the same choice as in
 * Android's settings for the app); before that it's a preference that each screen applies ([LocalizedActivity]).
 */
object Language {
    private const val KEY = "language"

    /** The languages of res/values-*, each by its own name; an empty tag is the device's language. */
    val TAGS = listOf("", "en-US", "de", "es", "es-ES", "fr", "pt", "ru", "uk", "ja")
    private val NAMES = listOf("English", "Deutsch", "Español", "Español (España)", "Français",
        "Português (Brasil)", "Русский", "Українська", "日本語")

    fun names(context: Context): List<String> = listOf(context.getString(R.string.language_auto)) + NAMES

    /** The picked language's place in [TAGS]. */
    fun index(context: Context): Int = indexOf(tag(context))

    /** Android's own settings may give a tag that's more exact than ours, such as de-AT. */
    fun indexOf(tag: String): Int {
        if (tag.isEmpty()) return 0
        val exact = TAGS.indexOfFirst { it.equals(tag, ignoreCase = true) }
        if (exact > 0) return exact
        val language = Locale.forLanguageTag(tag).language
        return TAGS.indexOfFirst { it.isNotEmpty() && Locale.forLanguageTag(it).language == language }.coerceAtLeast(0)
    }

    fun tag(context: Context): String =
        if (Build.VERSION.SDK_INT >= 33) {
            val locales = context.getSystemService(LocaleManager::class.java).applicationLocales
            if (locales.isEmpty) "" else locales[0].toLanguageTag()
        } else {
            context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).getString(KEY, "") ?: ""
        }

    fun pick(activity: Activity, i: Int) {
        if (Build.VERSION.SDK_INT >= 33) { // Android restarts the screens itself
            activity.getSystemService(LocaleManager::class.java).applicationLocales = LocaleList.forLanguageTags(TAGS[i])
        } else {
            activity.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE).edit().putString(KEY, TAGS[i]).apply()
            activity.recreate()
        }
    }

    /** What to change in a screen's configuration, or null if nothing: Android 13 has done it already. */
    fun override(context: Context): Configuration? {
        val tag = if (Build.VERSION.SDK_INT >= 33) "" else tag(context)
        if (tag.isEmpty()) return null
        return Configuration().apply {
            fontScale = 0f // 0: not changed by this
            setLocales(LocaleList.forLanguageTags(tag))
        }
    }

    /** [context] with its texts in the picked language, for what outlives a screen. */
    fun wrap(context: Context): Context = override(context)?.let { context.createConfigurationContext(it) } ?: context
}

/** A screen in the language picked in Settings. */
abstract class LocalizedActivity : Activity() {
    private var language = ""

    override fun attachBaseContext(base: Context) {
        super.attachBaseContext(base)
        language = Language.tag(base)
        Language.override(base)?.let { applyOverrideConfiguration(it) }
    }

    override fun onRestart() {
        super.onRestart()
        // Picked in Settings while this screen was behind it. Android 13 and later restart it themselves.
        if (Build.VERSION.SDK_INT < 33 && Language.tag(this) != language) recreate()
    }
}
