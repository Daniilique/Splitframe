package dev.splitframe

import android.app.Activity
import android.content.Context

/** The app from GitHub is free: nothing to buy, no trial. (The play build has its own Unlock.) */
@Suppress("UNUSED_PARAMETER")
object Unlock {
    var onChange: (() -> Unit)? = null
    fun refresh(context: Context) {}
    fun mayConnect(context: Context) = true
    fun streamStarted(context: Context) {}
    fun status(context: Context): Status? = null
    fun open(activity: Activity) {}
}
