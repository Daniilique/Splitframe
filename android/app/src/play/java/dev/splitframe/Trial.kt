package dev.splitframe

/** The free trial's rules, apart from Android so they can be tested. Times are in milliseconds. */
object Trial {
    const val DAYS = 7
    const val DAY_MS = 24 * 60 * 60 * 1000L

    /**
     * Days left, counting a started day as a whole one: [DAYS] down to 1, then 0 once it's over.
     * [start] is when the first stream started, 0 if there hasn't been one. A clock set back to before
     * then counts as no time passed.
     */
    fun daysLeft(start: Long, now: Long): Int {
        if (start == 0L) return DAYS
        val left = DAYS * DAY_MS - (now - start).coerceAtLeast(0)
        return if (left <= 0) 0 else ((left + DAY_MS - 1) / DAY_MS).toInt()
    }

    /**
     * Whether the app is bought, after Google Play answered. Without internet, Play can forget a purchase
     * for a while, so "not bought" ([found] false) only counts when [online] (a refund, or another account).
     */
    fun bought(before: Boolean, found: Boolean, online: Boolean) = found || (before && !online)
}
