package dev.splitframe

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.LinearLayout
import android.widget.TextView

/** Buying the full version: what it is, its price, and getting an earlier purchase back. */
class UnlockActivity : Activity() {

    private lateinit var heading: TextView
    private lateinit var intro: TextView
    private lateinit var note: TextView
    private lateinit var button: TextView
    private lateinit var restore: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        title = "Full version"
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun add(view: View, top: Int) = column.addView(view,
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) })

        add(Metro.backBar(this, "Full version"), 0)
        heading = Metro.text(this, "", if (Metro.large(this)) 34f else 28f, Metro.INK, Metro.display(this, 700))
        add(heading, 24)
        intro = Metro.text(this, "", 15f, Metro.HINT).apply { setLineSpacing(0f, 1.15f) }
        add(intro, 8)
        fun point(title: String, text: String) = Metro.row(this, title, text, R.drawable.ic_check)
        add(Metro.group(this, listOf(
            point("Pay once", "It's not a subscription."),
            point("Everything included", "Picture, touch, pen, keyboard, sound and clipboard."),
            point("On all your Android devices", "With the same Google account."),
            point("Free on the computer", "The program for Windows, Mac and Linux costs nothing."),
        )), 24)
        note = Metro.text(this, "", 14f, Metro.INK).apply { setLineSpacing(0f, 1.15f) }
        add(note, 20)
        button = Metro.primaryButton(this, "") { press() }
        add(button, 16)
        restore = Metro.textButton(this, "I've already bought it") { Billing.refresh(this, restore = true) }
        column.addView(restore, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            topMargin = dp(8)
        })
        setContentView(Metro.screen(this, column, SCROLL_ID))
        show()
    }

    override fun onResume() {
        super.onResume()
        Unlock.onChange = { show() }
        Billing.refresh(this)
        show()
    }

    override fun onPause() {
        super.onPause()
        Unlock.onChange = null
    }

    private fun press() = when {
        Unlock.isBought(this) -> finish()
        Billing.price != null -> Billing.buy(this)
        else -> Billing.retry(this) // no price because of a problem: "Try again"
    }

    private fun show() {
        val device = SettingsActivity.deviceNoun(this)
        val bought = Unlock.isBought(this)
        val left = Unlock.daysLeft(this)
        heading.text = when {
            bought -> "It's yours"
            left == 0 -> "Your free trial is over"
            Unlock.trialStarted(this) -> "${Unlock.days(left)} left to try it"
            else -> "Try it free for ${Unlock.days(Trial.DAYS)}"
        }
        intro.text = when {
            bought -> "Thank you for buying Splitframe."
            left == 0 -> "Buy Splitframe to keep using this $device as a second screen."
            Unlock.trialStarted(this) -> "Everything works until then. You can buy Splitframe now or later."
            else -> "The days start counting the first time you connect. You can buy Splitframe now or later."
        }
        val message = when {
            bought -> null
            Billing.pending -> "Google Play is waiting for your payment. Splitframe unlocks when it arrives."
            else -> Billing.problem
        }
        note.text = message
        note.visibility = if (message == null) View.GONE else View.VISIBLE
        val price = Billing.price
        button.text = when {
            bought -> "Done"
            price != null -> "Buy for $price"
            message != null -> "Try again"
            else -> "Asking Google Play for the price…"
        }
        button.isEnabled = bought || !Billing.pending && (price != null || message != null)
        button.alpha = if (button.isEnabled) 1f else 0.5f
        restore.visibility = if (bought) View.GONE else View.VISIBLE
    }

    private fun dp(v: Int) = Metro.dp(this, v)

    companion object {
        private const val SCROLL_ID = 0x5c031
    }
}
