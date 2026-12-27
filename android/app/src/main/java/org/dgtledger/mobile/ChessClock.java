package org.dgtledger.mobile;

/**
 * Manual Fischer clock. All timestamps are elapsedRealtime milliseconds on one boot.
 * A delayed redraw never grants time or a chance to play after the flag.
 */
final class ChessClock {
    enum Phase { READY, RUNNING, PAUSED, FLAGGED }

    static final int MAX_MINUTES = 240;
    static final int MAX_INCREMENT = 180;

    final int baseSeconds;
    final int incrementSeconds;
    private long whiteMs;
    private long blackMs;
    private long measuredAt;
    private int presses;
    private Phase phase = Phase.READY;
    private boolean interrupted;

    ChessClock(int baseSeconds, int incrementSeconds) {
        if (baseSeconds < 1 || baseSeconds > MAX_MINUTES * 60
                || incrementSeconds < 0 || incrementSeconds > MAX_INCREMENT) {
            throw new IllegalArgumentException("Invalid clock settings");
        }
        this.baseSeconds = baseSeconds;
        this.incrementSeconds = incrementSeconds;
        whiteMs = blackMs = baseSeconds * 1000L;
    }

    static ChessClock restore(int baseSeconds, int incrementSeconds, long whiteMs, long blackMs,
                              int presses, Phase phase, long measuredAt, boolean interrupted,
                              boolean sameBoot, long now) {
        ChessClock clock = new ChessClock(baseSeconds, incrementSeconds);
        clock.whiteMs = whiteMs;
        clock.blackMs = blackMs;
        clock.presses = presses;
        clock.measuredAt = measuredAt;
        clock.phase = phase;
        clock.interrupted = interrupted;
        // elapsedRealtime starts over after a restart. Preserve the last checkpoint
        // and let the players decide whether to resume or reset.
        if (phase == Phase.RUNNING && !sameBoot) {
            clock.interrupt();
        } else {
            clock.tick(now);
        }
        return clock;
    }

    Phase phase() { return phase; }
    boolean interrupted() { return interrupted; }
    int presses() { return presses; }
    boolean whiteTurn() { return presses % 2 == 0; }
    long measuredAt() { return measuredAt; }
    long remaining(boolean white) { return white ? whiteMs : blackMs; }

    private void interrupt() {
        interrupted = true;
        phase = Phase.PAUSED;
    }

    void tick(long now) {
        if (phase != Phase.RUNNING) return;
        if (now < measuredAt) {
            interrupt();
            return;
        }
        long left = Math.max(0, remaining(whiteTurn()) - (now - measuredAt));
        measuredAt = now;
        if (whiteTurn()) whiteMs = left;
        else blackMs = left;
        if (left == 0) phase = Phase.FLAGGED;
    }

    void start(long now) {
        if (phase != Phase.READY && phase != Phase.PAUSED) return;
        interrupted = false;
        measuredAt = now;
        phase = Phase.RUNNING;
    }

    void pause(long now) {
        tick(now);
        if (phase == Phase.RUNNING) phase = Phase.PAUSED;
    }

    boolean press(boolean white, long now) {
        tick(now);
        if (phase != Phase.RUNNING || white != whiteTurn()) return false;
        if (white) whiteMs += incrementSeconds * 1000L;
        else blackMs += incrementSeconds * 1000L;
        presses++;
        return true;
    }

    // Refresh at the next change of a displayed digit, including the exact flag.
    long nextDisplayMs() {
        if (phase != Phase.RUNNING) return 0;
        long left = remaining(whiteTurn());
        return 1 + (left - 1) % (left <= 10_000 ? 100 : 1000);
    }

    static String display(long ms) {
        if (ms <= 10_000) {
            long tenths = (ms + 99) / 100;
            return "0:" + two(tenths / 10) + "." + (tenths % 10);
        }
        long seconds = (ms + 999) / 1000;
        long minutes = seconds / 60;
        String lead = minutes >= 60 ? minutes / 60 + ":" + two(minutes % 60)
                : Long.toString(minutes);
        return lead + ":" + two(seconds % 60);
    }

    private static String two(long value) {
        return value < 10 ? "0" + value : Long.toString(value);
    }
}
