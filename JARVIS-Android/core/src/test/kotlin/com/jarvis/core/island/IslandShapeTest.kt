package com.jarvis.core.island

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs

/** v1.1 island shapes: the ring hugs the punch-hole camera, the notch hangs from the top edge, both open into the full card. */
class IslandShapeTest {
    private val d = 2.75f
    private val hole = RectPx(500, 40, 580, 120)                     // a centred punch-hole, 80 px
    private fun inputs(shape: IslandShape, cut: List<RectPx> = listOf(hole), expanded: Boolean = false, w: Int = 1080, h: Int = 2400) =
        IslandInputs(w, h, d, 0, 140, InsetsPx(top = 140), cut, IslandConfig(shape = shape), expanded)

    @Test fun ringIsASquareFrameCentredOnTheCamera() {
        val p = IslandGeometry.place(inputs(IslandShape.RING))
        assertEquals(p.width, p.height)
        assertTrue(abs(p.bounds.centerX - hole.centerX) <= 1f)
        assertTrue(abs(p.bounds.centerY - hole.centerY) <= 1f)
        assertTrue(p.width > hole.width && p.width < hole.width + 60)
        assertEquals(listOf(hole), p.keepOut)
        assertTrue(p.hit.width >= (48 * d).toInt() && p.hit.height >= (48 * d).toInt())
    }

    @Test fun ringBesideACornerCameraStillHugsIt() {
        val corner = RectPx(80, 40, 160, 120)
        val p = IslandGeometry.place(inputs(IslandShape.RING, listOf(corner)))
        assertTrue(abs(p.bounds.centerX - corner.centerX) <= 1f)
    }

    @Test fun ringOpensIntoTheFullCardUnderTheCamera() {
        val p = IslandGeometry.place(inputs(IslandShape.RING, expanded = true))
        assertTrue(p.width > 400 && p.height > 200)
        assertTrue(p.x >= 0 && p.x + p.width <= 1080)
    }

    @Test fun ringWithoutACameraFallsBackToThePill() {
        val ring = IslandGeometry.place(inputs(IslandShape.RING, emptyList()))
        val pill = IslandGeometry.place(inputs(IslandShape.PILL, emptyList()))
        assertEquals(pill.bounds, ring.bounds)
    }

    @Test fun notchHangsFromTheTopAndCoversTheCamera() {
        val p = IslandGeometry.place(inputs(IslandShape.NOTCH))
        assertEquals(0, p.y)
        assertTrue(p.x < hole.left && p.x + p.width > hole.right)
        assertTrue(p.height >= hole.bottom)
        val open = IslandGeometry.place(inputs(IslandShape.NOTCH, expanded = true))
        assertEquals(0, open.y)
        assertTrue(open.height > p.height)
    }
}
