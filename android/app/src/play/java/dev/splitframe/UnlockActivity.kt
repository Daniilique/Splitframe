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
class UnlockActivity : LocalizedActivity() {

    private lateinit var heading: TextView
    private lateinit var intro: TextView
    private lateinit var note: TextView
    private lateinit var button: TextView
    private lateinit var restore: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Metro.applyTheme(this)
        title = getString(R.string.full_version)
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun add(view: View, top: Int) = column.addView(view,
            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) })

        add(Metro.backBar(this, getString(R.string.full_version)), 0)
        heading = Metro.text(this, "", if (Metro.large(this)) 34f else 28f, Metro.INK, Metro.display(this, 700))
        add(heading, 24)
        intro = Metro.text(this, "", 15f, Metro.HINT).apply { setLineSpacing(0f, 1.15f) }
        add(intro, 8)
        fun point(title: String, text: String) = Metro.row(this, title, text, R.drawable.ic_check)
        add(Metro.group(this, listOf(
            point(getString(R.string.point_once), getString(R.string.point_once_text)),
            point(getString(R.string.point_all), getString(R.string.point_all_text)),
            point(getString(R.string.point_devices), getString(R.string.point_devices_text)),
            point(getString(R.string.point_computer), getString(R.string.point_computer_text)),
        )), 24)
        note = Metro.text(this, "", 14f, Metro.INK).apply { setLineSpacing(0f, 1.15f) }
        add(note, 20)
        button = Metro.primaryButton(this, "") { press() }
        add(button, 16)
        restore = Metro.textButton(this, getString(R.string.restore)) { Billing.refresh(this, restore = true) }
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
        val bought = Unlock.isBought(this)
        val left = Unlock.daysLeft(this)
        heading.text = when {
            bought -> getString(R.string.heading_bought)
            left == 0 -> getString(R.string.trial_over)
            Unlock.trialStarted(this) -> Unlock.days(this, R.plurals.heading_left)
            else -> getString(R.string.heading_free, Trial.DAYS)
        }
        intro.text = when {
            bought -> getString(R.string.intro_bought)
            left == 0 -> getString(SettingsActivity.perDevice(this, R.string.intro_over_tablet, R.string.intro_over_phone))
            Unlock.trialStarted(this) -> getString(R.string.intro_running)
            else -> getString(R.string.intro_before)
        }
        val message = when {
            bought -> null
            Billing.pending -> getString(R.string.pending)
            else -> Billing.problem
        }
        note.text = message
        note.visibility = if (message == null) View.GONE else View.VISIBLE
        val price = Billing.price
        button.text = when {
            bought -> getString(R.string.done)
            price != null -> getString(R.string.buy_for, price)
            message != null -> getString(R.string.try_again)
            else -> getString(R.string.asking_price)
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
