package dev.splitframe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** A 2000×1000 screen with a 1600×1000 picture in the middle (black bars left and right). */
class ZoomTest {
    private var dx = 0f
    private var dy = 0f
    private val zoom = Zoom { _, x, y -> dx = x; dy = y }.apply { place(2000, 1000, 200, 0, 1600, 1000) }

    @Test fun notZoomed() {
        assertEquals(0.5f, zoom.pictureX(1000f), 1e-4f)
        assertEquals(0f, zoom.pictureX(100f), 0f) // on the black bar
        assertEquals(1f, zoom.pictureX(1950f), 0f)
        assertFalse(zoom.active)
    }

    @Test fun whatIsUnderTheFingersStaysThere() {
        val (px, py) = zoom.pictureX(1300f) to zoom.pictureY(400f)
        zoom.pinch(2f, 1300f, 400f, 1300f, 400f)
        assertEquals(px, zoom.pictureX(1300f), 1e-4f)
        assertEquals(py, zoom.pictureY(400f), 1e-4f)
        zoom.pinch(1.2f, 1300f, 400f, 1250f, 380f) // and follows them
        assertEquals(px, zoom.pictureX(1250f), 1e-4f)
        assertEquals(py, zoom.pictureY(380f), 1e-4f)
    }

    @Test fun edgesStayAtTheScreensEdges() {
        zoom.pinch(3f, 1000f, 500f, 1000f, 500f)
        zoom.pinch(1f, 0f, 0f, 99999f, 99999f)
        assertEquals(0f, zoom.pictureX(0f), 1e-4f)
        assertEquals(0f, zoom.pictureY(0f), 1e-4f)
        zoom.pinch(1f, 0f, 0f, -99999f, -99999f)
        assertEquals(1f, zoom.pictureX(2000f), 1e-4f)
        assertEquals(1f, zoom.pictureY(1000f), 1e-4f)
    }

    @Test fun zoomingOutEndsWhereItBegan() {
        zoom.pinch(4f, 300f, 900f, 300f, 900f)
        zoom.pinch(0.01f, 1500f, 100f, 1500f, 100f)
        assertFalse(zoom.active)
        assertEquals(0f, dx, 1e-3f)
        assertEquals(0f, dy, 1e-3f)
    }

    @Test fun limitsAndSettling() {
        zoom.pinch(100f, 1000f, 500f, 1000f, 500f)
        assertEquals(Zoom.MAX, zoom.scale, 0f)
        zoom.reset()
        zoom.pinch(1.05f, 1000f, 500f, 1000f, 500f)
        assertTrue(zoom.active)
        zoom.settle()
        assertFalse(zoom.active)
    }

    @Test fun turningTheDeviceEndsTheZoom() {
        zoom.pinch(2f, 1000f, 500f, 1000f, 500f)
        zoom.place(2000, 1000, 200, 0, 1600, 1000) // the same again: kept
        assertTrue(zoom.active)
        zoom.place(1000, 2000, 0, 200, 1000, 1600)
        assertFalse(zoom.active)
        assertEquals(0.5f, zoom.pictureY(1000f), 1e-4f)
    }
}
