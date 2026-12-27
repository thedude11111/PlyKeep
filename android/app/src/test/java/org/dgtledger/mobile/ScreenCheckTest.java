package org.dgtledger.mobile;

import org.junit.Test;
import static org.junit.Assert.*;

public final class ScreenCheckTest {
    @Test public void liveLinkMayFallBehindWhileUsbContinues() {
        ScreenCheck check = new ScreenCheck();
        check.begin(1_000, true);
        check.acknowledged(2_000);
        check.acknowledged(7_000);
        check.wifiBlocked();
        for (int i = 3_000; i <= 30_000; i += 3_000) check.usb(i);
        check.end(31_000);
        // No after-the-fact credit for catching up on unlock.
        check.acknowledged(31_100);
        check.usb(32_000);
        check.end(45_000);
        ScreenCheck.Report r = check.last();
        assertEquals(30_000L, r.duration());
        assertEquals(10, r.reads());
        assertEquals(3_000L, r.usbGap());
        assertEquals(2, r.replies());
        assertEquals(24_000L, r.liveGap());
        assertTrue(r.blocked());
    }

    @Test public void leadingAndInternalSilenceCountAndShortWakesDoNotReplaceEvidence() {
        ScreenCheck check = new ScreenCheck();
        check.usb(10);
        check.begin(25_000, true);
        check.begin(26_000, true);
        check.usb(38_000);
        check.acknowledged(28_000);
        check.acknowledged(45_000);
        check.usb(49_000);
        check.end(51_000);
        check.begin(54_000, true);
        check.end(54_350);
        assertEquals(13_000L, check.last().usbGap());
        assertEquals(17_000L, check.last().liveGap());
        assertFalse(check.last().blocked());
    }

    @Test public void absentAndDisabledLiveRepliesAreDistinct() {
        ScreenCheck check = new ScreenCheck();
        assertNull(check.last());
        check.begin(100, true);
        check.end(40_100);
        assertTrue(check.last().sharing());
        assertEquals(0, check.last().replies());
        assertEquals(40_000L, check.last().liveGap());
        assertEquals(40_000L, check.last().usbGap());
        check.begin(41_000, false);
        check.acknowledged(42_000);
        check.wifiBlocked();
        check.usb(44_000);
        check.end(46_000);
        assertEquals(1, check.last().reads());
        assertFalse(check.last().sharing());
        assertFalse(check.last().blocked());
        assertEquals(0, check.last().replies());
    }

    @Test public void receiptsAreSeparateFromLiveSharingAndMayArriveAfterWake() {
        ScreenCheck check = new ScreenCheck();
        check.begin(1_000, false);
        check.queued();
        check.end(14_000);
        check.receipt();
        assertEquals(1, check.last().queued());
        assertEquals(0, check.last().receipts());
        check.begin(17_000, false);
        check.queued();
        check.receipt();
        check.end(24_000);
        assertEquals(1, check.last().queued());
        assertEquals(1, check.last().receipts());
        assertEquals(0, check.last().replies());
    }
}
