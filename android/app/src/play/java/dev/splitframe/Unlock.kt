package dev.splitframe

import android.app.Activity
import android.content.Context
import android.content.Intent

/**
 * The Google Play version: free for [Trial.DAYS] days from the first time it shows a PC's screen, then a
 * one-time purchase ([Billing]). Checked only when connecting, so a stream is never cut off.
 *
 * What it knows is kept on the tablet only. Reinstalling the app starts a new trial; that's accepted,
 * because preventing it would take an account or a server.
 */
object Unlock {
    private const val KEY_TRIAL_START = "trial_start"
    private const val KEY_BOUGHT = "bought"

    /** Called on the main thread when the price, the purchase or a problem changes. */
    var onChange: (() -> Unit)? = null

    private fun prefs(context: Context) = context.getSharedPreferences("unlock", Context.MODE_PRIVATE)

    /** Asks Google Play whether the app is bought. */
    fun refresh(context: Context) = Billing.refresh(context)

    fun isBought(context: Context) = prefs(context).getBoolean(KEY_BOUGHT, false)

    fun setBought(context: Context, bought: Boolean) = prefs(context).edit().putBoolean(KEY_BOUGHT, bought).apply()

    fun daysLeft(context: Context) =
        Trial.daysLeft(prefs(context).getLong(KEY_TRIAL_START, 0), System.currentTimeMillis())

    fun trialStarted(context: Context) = prefs(context).getLong(KEY_TRIAL_START, 0) != 0L

    fun mayConnect(context: Context) = isBought(context) || daysLeft(context) > 0

    /** The PC's picture is showing: the trial starts the first time. */
    fun streamStarted(context: Context) {
        if (!trialStarted(context)) prefs(context).edit().putLong(KEY_TRIAL_START, System.currentTimeMillis()).apply()
    }

    fun status(context: Context): Status = when {
        isBought(context) -> Status(context.getString(R.string.full_version), context.getString(R.string.status_bought), true)
        !trialStarted(context) -> Status(context.getString(R.string.status_free, Trial.DAYS),
            context.getString(R.string.status_free_text), false)
        daysLeft(context) > 0 -> Status(days(context, R.plurals.status_left),
            context.getString(R.string.status_left_text), false)
        else -> Status(context.getString(R.string.trial_over), context.getString(R.string.trial_over_text), false)
    }

    /** [text] with the days left in it. */
    fun days(context: Context, text: Int) =
        daysLeft(context).let { context.resources.getQuantityString(text, it, it) }

    fun open(activity: Activity) = activity.startActivity(Intent(activity, UnlockActivity::class.java))
}
