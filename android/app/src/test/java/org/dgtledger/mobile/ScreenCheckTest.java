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
        assertTrue(check.last().blocked());
        assertEquals(0, check.last().replies());
    }

    @Test public void receiptsAreSeparateFromLiveSharingAndMayArriveAfterWake() {
        ScreenCheck check = new ScreenCheck();
        check.begin(1_000, false);
        check.queued("first", 4_000);
        check.end(14_000);
        check.receipt("first", 15_500);
        assertEquals(1, check.last().queued());
        assertEquals(0, check.last().receipts());
        assertEquals(-1, check.last().confirmedIn());
        assertEquals(1_500, check.last().caughtUpAfter());
        check.begin(17_000, false);
        check.queued("second", 19_000);
        check.receipt("second", 20_200);
        check.end(24_000);
        assertEquals(1, check.last().queued());
        assertEquals(1, check.last().receipts());
        assertEquals(0, check.last().replies());
        assertEquals(1_200, check.last().confirmedIn());
        assertEquals(-1, check.last().caughtUpAfter());
    }

    @Test public void olderReceiptsCannotConfirmTheLastQueue() {
        ScreenCheck check = new ScreenCheck();
        check.begin(1_000, true);
        check.queued("one", 2_000);
        check.receipt("one", 3_000);
        check.queued("two", 5_000);
        check.queued("two", 5_100);
        check.receipt("one", 6_000);
        check.end(8_000);
        assertEquals(2, check.last().queued());
        assertEquals(2, check.last().receipts());
        assertEquals(-1, check.last().confirmedIn());
        check.receipt("one", 10_000);
        assertEquals(-1, check.last().caughtUpAfter());
        check.begin(11_000, false);
        check.receipt("two", 12_000);
        check.end(12_500);
        check.receipt("two", 13_000);
        assertEquals(4_000, check.last().caughtUpAfter());
        assertEquals(2, check.last().receipts());
    }

    @Test public void aNewReportReplacesTheWaitingCursor() {
        ScreenCheck check = new ScreenCheck();
        check.begin(1_000, true);
        check.queued("older", 4_000);
        check.end(6_000);
        check.begin(8_000, true);
        check.queued("newer", 9_000);
        check.end(14_000, true);
        check.receipt("older", 15_000);
        assertEquals(-1, check.last().caughtUpAfter());
        check.receipt("newer", 16_000);
        assertTrue(check.last().stopped());
        assertTrue(check.last().summary().contains("2 s after capture stopped"));
    }

    @Test public void summaryContainsOnlyCountersTimingsAndPowerHints() {
        ScreenCheck check = new ScreenCheck();
        check.begin(20_000, false);
        check.queued("never-include-a-cursor", 22_000);
        check.observePower(true, false);
        check.observePower(false, true);
        check.wifiBlocked();
        check.usb(24_000);
        check.end(26_000);
        String text = check.last().summary();
        assertEquals("PlyKeep screen-off check · 6 s until the screen came on"
                + "\nUSB reads 1, longest gap 4 s"
                + "\nLive sharing off"
                + "\nGames queued 1, archive receipts while off 0"
                + "\nLast queued game — no matching receipt observed"
                + "\nWi-Fi block reported yes, Battery Saver observed yes, Data Saver on metered Wi-Fi observed yes", text);
        check.begin(50_000, false);
        check.end(56_000);
        assertFalse(check.last().blocked());
        assertFalse(check.last().batterySaver());
        assertFalse(check.last().meteredSaver());
        assertFalse(check.last().summary().contains("cursor"));
    }
}
