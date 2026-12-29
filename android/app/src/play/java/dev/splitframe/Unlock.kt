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
        isBought(context) -> Status("Full version", "Bought. Thank you!", true)
        !trialStarted(context) -> Status("Free for ${Trial.DAYS} days",
            "Starts the first time you connect. After that, you pay once to keep using it.", false)
        daysLeft(context) > 0 -> Status("Free trial: ${days(daysLeft(context))} left",
            "After that, you pay once to keep using it.", false)
        else -> Status("Your free trial is over", "Pay once to keep using Splitframe.", false)
    }

    fun days(n: Int) = if (n == 1) "1 day" else "$n days"

    fun open(activity: Activity) = activity.startActivity(Intent(activity, UnlockActivity::class.java))
}
