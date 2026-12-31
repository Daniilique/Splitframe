package dev.splitframe

/**
 * Where the picture is while it's zoomed with two fingers, in the coordinates of the screen around it.
 * Only the picture on this device grows: the PC's monitor stays as it is, and touches are translated back.
 * [onChange] gets the scale and how far the picture's top left corner moved from its normal place.
 */
class Zoom(private val onChange: (scale: Float, dx: Float, dy: Float) -> Unit) {

    var scale = 1f
        private set
    val active get() = scale > 1f

    private var screenW = 0f
    private var screenH = 0f

    // The picture's normal place (between the black bars) and its top left corner now
    private var homeX = 0f
    private var homeY = 0f
    private var width = 0f
    private var height = 0f
    private var x = 0f
    private var y = 0f

    /** The screen's size and the picture's normal place in it. A change (such as turning the device) ends the zoom. */
    fun place(screenW: Int, screenH: Int, left: Int, top: Int, width: Int, height: Int) {
        val now = listOf(screenW, screenH, left, top, width, height).map { it.toFloat() }
        if (now == listOf(this.screenW, this.screenH, homeX, homeY, this.width, this.height)) return
        this.screenW = now[0]; this.screenH = now[1]
        homeX = now[2]; homeY = now[3]
        this.width = now[4]; this.height = now[5]
        reset()
    }

    fun reset() {
        scale = 1f
        x = homeX; y = homeY
        changed()
    }

    /** The fingers' middle moved from ([fromX], [fromY]) to ([toX], [toY]), and they spread by [factor]. */
    fun pinch(factor: Float, fromX: Float, fromY: Float, toX: Float, toY: Float) {
        val next = (scale * factor).coerceIn(1f, MAX)
        val f = next / scale
        x = fit(toX - (fromX - x) * f, width * next, screenW, homeX + width * (1 - next) / 2)
        y = fit(toY - (fromY - y) * f, height * next, screenH, homeY + height * (1 - next) / 2)
        scale = next
        changed()
    }

    fun move(dx: Float, dy: Float) = pinch(1f, 0f, 0f, dx, dy)

    /** The fingers lifted: almost not zoomed is meant to be not zoomed. */
    fun settle() {
        if (scale != 1f && scale < NEARLY_ONE) reset()
    }

    /** A place on the screen as a part (0 to 1) of the PC's monitor; beside the picture, its edge. */
    fun pictureX(screenX: Float) = part(screenX - x, width)
    fun pictureY(screenY: Float) = part(screenY - y, height)

    private fun part(offset: Float, size: Float) = if (size == 0f) 0f else (offset / (size * scale)).coerceIn(0f, 1f)

    /** Keeps the picture over the whole screen where it's larger than it, and in the middle where it isn't. */
    private fun fit(start: Float, size: Float, screen: Float, middle: Float) =
        if (size <= screen) middle else start.coerceIn(screen - size, 0f)

    private fun changed() = onChange(scale, x - homeX, y - homeY)

    companion object {
        const val MAX = 5f
        private const val NEARLY_ONE = 1.08f
    }
}
