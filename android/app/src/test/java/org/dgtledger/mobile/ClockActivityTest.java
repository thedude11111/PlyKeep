package org.dgtledger.mobile;

import android.content.SharedPreferences;

import org.junit.Test;

import java.lang.reflect.Proxy;
import java.util.Map;

import static org.dgtledger.mobile.ChessClock.Phase.*;
import static org.junit.Assert.*;

public class ClockActivityTest {
    // A read-only checkpoint after White's first move. A status poll must never
    // edit it, even if Black runs out of time while the clock screen is closed.
    private static SharedPreferences checkpoint() {
        Map<String, Object> saved = Map.of("base", 10, "increment", 2, "phase", "RUNNING",
                "presses", 1, "whiteMs", 11_000L, "blackMs", 3_500L,
                "at", 12_000L, "boot", "boot-1");
        return (SharedPreferences) Proxy.newProxyInstance(SharedPreferences.class.getClassLoader(),
                new Class<?>[]{SharedPreferences.class}, (proxy, method, args) -> {
                    if (!method.getName().startsWith("get") || method.getParameterCount() != 2)
                        throw new AssertionError(method.getName());
                    return saved.getOrDefault(args[0], args[1]);
                });
    }

    @Test public void repeatedBackgroundChecksAndReopeningUseTheSameDeadline() {
        SharedPreferences saved = checkpoint();
        ChessClock live = ClockActivity.restoreClock(saved, "boot-1", 15_499);
        assertEquals(RUNNING, live.phase());
        assertEquals(1, live.remaining(false));
        assertFalse(live.press(true, 15_499));
        assertEquals(1, live.presses());
        ChessClock ended = ClockActivity.restoreClock(saved, "boot-1", 15_500);
        assertEquals(FLAGGED, ended.phase());
        assertFalse(ended.press(false, 15_500));
        assertEquals(0, ended.remaining(false));
        assertEquals(11_000, ended.remaining(true));
        assertEquals(FLAGGED, ClockActivity.restoreClock(saved, "boot-1", 150_000).phase());
    }

    @Test public void rebootLeavesAnInterruptedClockPausedAtItsLastCheckpoint() {
        ChessClock paused = ClockActivity.restoreClock(checkpoint(), "boot-2", 150_000);
        assertEquals(PAUSED, paused.phase());
        assertTrue(paused.interrupted());
        assertEquals(3_500, paused.remaining(false));
    }
}
