package org.dgtledger.mobile;

import static org.junit.Assert.*;

import org.junit.Test;

import static org.dgtledger.mobile.ChessClock.Phase.*;

public class ChessClockTest {
    private static final boolean WHITE = true, BLACK = false;

    private static ChessClock recreate(ChessClock clock, boolean sameBoot, long now) {
        return ChessClock.restore(clock.baseSeconds, clock.incrementSeconds,
                clock.remaining(WHITE), clock.remaining(BLACK), clock.presses(), clock.phase(),
                clock.measuredAt(), clock.interrupted(), sameBoot, now);
    }

    @Test public void onlyAnExplicitStartAndTheMovingPlayerCanAdvance() {
        ChessClock clock = new ChessClock(300, 2);
        assertFalse(clock.press(WHITE, 100));
        clock.tick(20_000);
        assertEquals(READY, clock.phase());
        clock.start(20_000);
        clock.start(20_900); // A stale Start action cannot give White back 900 ms.
        assertFalse(clock.press(BLACK, 21_000));
        assertTrue(clock.press(WHITE, 21_500));
        assertFalse(clock.press(WHITE, 21_501));
        assertFalse(clock.whiteTurn());
        assertEquals(300_500, clock.remaining(WHITE));
        assertTrue(clock.press(BLACK, 24_999));
        assertTrue(clock.whiteTurn());
        assertEquals(298_501, clock.remaining(BLACK));
        assertEquals(2, clock.presses());
    }

    @Test public void exactDeadlineWinsOverAnIncrementOrPause() {
        ChessClock clock = new ChessClock(1, 60);
        clock.start(400);
        assertFalse(clock.press(WHITE, 1400));
        clock.pause(1401);
        clock.start(5000);
        assertEquals(FLAGGED, clock.phase());
        assertEquals(0, clock.remaining(WHITE));
        assertEquals(1000, clock.remaining(BLACK));
        assertEquals(0, clock.presses());
        assertEquals(0, clock.nextDisplayMs());
    }

    @Test public void lastMillisecondCanEarnIncrement() {
        ChessClock clock = new ChessClock(1, 1);
        clock.start(0);
        assertTrue(clock.press(WHITE, 999));
        assertEquals(1001, clock.remaining(WHITE));
        clock.pause(2000);
        assertEquals(FLAGGED, clock.phase());
        assertEquals(0, clock.remaining(BLACK));
        assertEquals(1001, clock.remaining(WHITE));
    }

    @Test public void pauseRestoresSamePlayerWithoutChargingTheBreak() {
        ChessClock clock = new ChessClock(60, 0);
        clock.start(1234);
        clock.press(WHITE, 2000);
        clock.pause(4567);
        assertFalse(clock.press(BLACK, 10_000));
        clock = recreate(clock, false, 123_456);
        assertEquals(PAUSED, clock.phase());
        assertFalse(clock.interrupted());
        assertFalse(clock.whiteTurn());
        clock.start(123_500);
        clock.tick(123_678);
        assertEquals(57_255, clock.remaining(BLACK));
        assertEquals(59_234, clock.remaining(WHITE));
    }

    @Test public void rotationAndLongScreenOffUseTheMonotonicIntervalOnce() {
        ChessClock clock = new ChessClock(90 * 60, 30);
        clock.start(10_000);
        clock.tick(11_003);
        clock.press(WHITE, 12_000);
        clock = recreate(clock, true, 2_712_000);
        assertEquals(RUNNING, clock.phase());
        assertEquals(2_700_000, clock.remaining(BLACK));
        assertEquals(5_428_000, clock.remaining(WHITE));
        clock = recreate(clock, true, 12_000_000);
        assertEquals(FLAGGED, clock.phase());
        assertFalse(clock.whiteTurn());
        assertEquals(0, clock.remaining(BLACK));
    }

    @Test public void aNewBootDoesNotSpendOrInventTime() {
        ChessClock clock = new ChessClock(60, 1);
        clock.start(1100);
        clock.tick(1800);
        // Even if the new boot has been running longer than the old one.
        clock = recreate(clock, false, 100_000);
        assertEquals(PAUSED, clock.phase());
        assertTrue(clock.interrupted());
        assertEquals(59_300, clock.remaining(WHITE));
        assertFalse(clock.press(WHITE, 100_001));
        clock.start(100_010);
        assertFalse(clock.interrupted());
        clock.tick(4);
        assertEquals(PAUSED, clock.phase());
        assertTrue(clock.interrupted());
    }

    @Test public void redrawFrequencyDoesNotChangeAPacedGame() {
        ChessClock clock = new ChessClock(60 * 60, 30);
        long now = 1_000_000;
        clock.start(now);
        long[] expected = {3_600_000, 3_600_000};
        for (int ply = 0; ply < 160; ply++) {
            int spent = 25 + (ply * 7919) % 60_000;
            for (int t = 0; t < spent; t += 313) clock.tick(now + t);
            now += spent;
            expected[ply % 2] += 30_000 - spent;
            assertTrue(clock.press(ply % 2 == 0, now));
            assertEquals(expected[0], clock.remaining(WHITE));
            assertEquals(expected[1], clock.remaining(BLACK));
        }
    }

    @Test public void digitsAndUpdatesRoundTowardTheDeadline() {
        assertEquals("4:00:00", ChessClock.display(14_400_000));
        assertEquals("1:00:00", ChessClock.display(3_599_999));
        assertEquals("59:59", ChessClock.display(3_599_000));
        assertEquals("1:00", ChessClock.display(59_500));
        assertEquals("0:11", ChessClock.display(10_001));
        assertEquals("0:10.0", ChessClock.display(10_000));
        assertEquals("0:09.9", ChessClock.display(9900));
        assertEquals("0:00.1", ChessClock.display(1));
        assertEquals("0:00.0", ChessClock.display(0));
        ChessClock clock = new ChessClock(12, 0);
        clock.start(1000);
        assertEquals(1000, clock.nextDisplayMs());
        clock.tick(2879);
        assertEquals(121, clock.nextDisplayMs());
        clock.tick(3000);
        assertEquals(100, clock.nextDisplayMs());
        clock.tick(12_996);
        assertEquals(4, clock.nextDisplayMs());
    }

    @Test public void customSettingsHaveBoundedIntegerInputs() {
        assertThrows(IllegalArgumentException.class, () -> new ChessClock(0, 1));
        assertThrows(IllegalArgumentException.class, () -> new ChessClock(60, -1));
        assertThrows(IllegalArgumentException.class, () -> new ChessClock(14401, 30));
        assertThrows(IllegalArgumentException.class, () -> new ChessClock(60, 181));
        ChessClock max = new ChessClock(14400, 180);
        assertEquals(14_400_000, max.remaining(BLACK));
    }
}
