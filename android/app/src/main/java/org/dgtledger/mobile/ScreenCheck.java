package org.dgtledger.mobile;

/** The last screen-off interval during capture. Counts only, in process memory. */
final class ScreenCheck {
    record Report(long duration, int reads, long usbGap, boolean sharing,
                  int replies, long liveGap, boolean blocked, int queued, int receipts) {}

    private long start = -1, lastRead, lastReply, usbGap, liveGap;
    private int reads, replies, queued, receipts;
    private boolean sharing, blocked;
    private volatile Report report;

    Report last() { return report; }

    synchronized void begin(long now, boolean sharing) {
        if (start >= 0) return;
        start = lastRead = lastReply = now;
        reads = replies = queued = receipts = 0;
        usbGap = liveGap = 0;
        this.sharing = sharing;
        blocked = false;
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
        if (start >= 0 && sharing) blocked = true;
    }

    synchronized void queued() {
        if (start >= 0) queued++;
    }

    synchronized void receipt() {
        if (start >= 0) receipts++;
    }

    synchronized void end(long now) {
        if (start < 0) return;
        // Include the initial and final silence. An unlock followed by immediate
        // catch-up must not disguise a missing response during the interval.
        if (now - start >= 5_000) {
            report = new Report(now - start, reads, Math.max(usbGap, now - lastRead), sharing,
                    replies, Math.max(liveGap, now - lastReply), blocked, queued, receipts);
        }
        start = -1;
    }
}
