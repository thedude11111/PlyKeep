package org.dgtledger.mobile;

/** One screen-off interval. Cursor matching stays private to this in-memory tracker. */
final class ScreenCheck {
    record Report(long duration, int reads, long usbGap, boolean sharing,
                  int replies, long liveGap, boolean blocked, int queued, int receipts,
                  boolean batterySaver, boolean meteredSaver, boolean stopped,
                  long confirmedIn, long caughtUpAfter) {
        Report caughtUp(long elapsed) {
            return new Report(duration, reads, usbGap, sharing, replies, liveGap, blocked,
                    queued, receipts, batterySaver, meteredSaver, stopped, confirmedIn, elapsed);
        }

        private static String seconds(long ms) {
            return ms < 1_000 ? "<1 s" : ms / 1_000 + " s";
        }

        // Only fixed labels, relative durations and counters. Never include state JSON,
        // game identifiers, pairing data, wall-clock times or device details.
        String summary() {
            String end = stopped ? "capture stopped" : "the screen came on";
            String delivery = queued == 0 ? "no game queued during this period"
                    : confirmedIn >= 0 ? "confirmed while off, " + seconds(confirmedIn) + " after queueing"
                    : caughtUpAfter >= 0 ? "confirmed " + seconds(caughtUpAfter) + " after " + end
                    : "no matching receipt observed";
            return "PlyKeep screen-off check · " + seconds(duration)
                    + (stopped ? " until capture stopped" : " until the screen came on")
                    + "\nUSB reads " + reads + ", longest gap " + seconds(usbGap)
                    + (sharing ? "\nLive replies " + replies + ", longest gap " + seconds(liveGap)
                               : "\nLive sharing off")
                    + "\nGames queued " + queued + ", archive receipts while off " + receipts
                    + "\nLast queued game — " + delivery
                    + "\nWi-Fi block reported " + (blocked ? "yes" : "no")
                    + ", Battery Saver observed " + (batterySaver ? "yes" : "no")
                    + ", Data Saver on metered Wi-Fi observed " + (meteredSaver ? "yes" : "no");
        }
    }

    private long start = -1, lastRead, lastReply, usbGap, liveGap;
    private int reads, replies, queued, receipts;
    private boolean sharing, blocked, batterySaver, meteredSaver;
    private String queuedCursor, waitingCursor;
    private long queuedAt, confirmedIn, endedAt;
    private volatile Report report;

    Report last() { return report; }

    synchronized void begin(long now, boolean sharing) {
        if (start >= 0) return;
        start = lastRead = lastReply = now;
        reads = replies = queued = receipts = 0;
        usbGap = liveGap = 0;
        this.sharing = sharing;
        blocked = batterySaver = meteredSaver = false;
        queuedCursor = null;
        confirmedIn = -1;
    }

    synchronized void observePower(boolean saver, boolean metered) {
        if (start < 0) return;
        batterySaver |= saver;
        meteredSaver |= metered;
    }

    synchronized void usb(long now) {
        if (start < 0 || now < lastRead) return;
        usbGap = Math.max(usbGap, now - lastRead);
        lastRead = now;
        reads++;
    }

    synchronized void acknowledged(long now) {
        if (start < 0 || now < lastReply || !sharing) return;
        liveGap = Math.max(liveGap, now - lastReply);
        lastReply = now;
        replies++;
    }

    synchronized void wifiBlocked() {
        // The archive also needs Wi-Fi when live sharing is switched off.
        if (start >= 0) blocked = true;
    }

    synchronized void queued(String cursor, long now) {
        if (start < 0 || now < start || cursor.isEmpty() || cursor.equals(queuedCursor)) return;
        queuedCursor = cursor;
        queuedAt = now;
        confirmedIn = -1;
        queued++;
    }

    synchronized void receipt(String cursor, long now) {
        if (cursor.equals(waitingCursor) && now >= endedAt) {
            report = report.caughtUp(now - endedAt);
            waitingCursor = null;
        }
        if (start < 0 || now < start) return;
        receipts++;
        if (cursor.equals(queuedCursor) && now >= queuedAt && confirmedIn < 0)
            confirmedIn = now - queuedAt;
    }

    void end(long now) { end(now, false); }

    synchronized void end(long now, boolean stopped) {
        if (start < 0) return;
        // Include the initial and final silence. An unlock followed by immediate
        // catch-up must not disguise a missing response during the interval.
        if (now - start >= 5_000) {
            endedAt = now;
            waitingCursor = confirmedIn < 0 ? queuedCursor : null;
            report = new Report(now - start, reads, Math.max(usbGap, now - lastRead), sharing,
                    replies, Math.max(liveGap, now - lastReply), blocked, queued, receipts,
                    batterySaver, meteredSaver, stopped, confirmedIn, -1);
        }
        queuedCursor = null;
        start = -1;
    }
}
