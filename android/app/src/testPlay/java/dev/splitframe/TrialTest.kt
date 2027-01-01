package dev.splitframe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TrialTest {
    private val start = 1_800_000_000_000L
    private fun after(days: Double) = Trial.daysLeft(start, start + (days * Trial.DAY_MS).toLong())

    @Test fun waitsForTheFirstStream() = assertEquals(7, Trial.daysLeft(0, start))

    @Test fun countsStartedDaysAsWholeOnes() {
        assertEquals(7, after(0.0))
        assertEquals(7, after(0.9))
        assertEquals(6, after(1.0))
        assertEquals(1, after(6.0))
        assertEquals(1, after(6.99))
    }

    @Test fun endsAfterSevenDays() {
        assertEquals(1, Trial.daysLeft(start, start + 7 * Trial.DAY_MS - 1))
        assertEquals(0, after(7.0))
        assertEquals(0, after(400.0))
    }

    @Test fun clockSetBackDoesNotAddDays() = assertEquals(7, after(-30.0))

    @Test fun aPurchaseSurvivesBeingOffline() {
        assertTrue(Trial.bought(before = true, found = false, online = false))
        assertFalse(Trial.bought(before = true, found = false, online = true)) // a refund
        assertTrue(Trial.bought(before = false, found = true, online = false))
        assertFalse(Trial.bought(before = false, found = false, online = false))
    }
}
