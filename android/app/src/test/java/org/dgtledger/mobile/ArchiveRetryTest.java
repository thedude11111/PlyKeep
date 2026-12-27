package org.dgtledger.mobile;

import static org.dgtledger.mobile.UploadJob.Trigger.*;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class ArchiveRetryTest {
    @Test public void liveRecoveryCanRetryDroppedArchiveButFlappingCannotFloodThePc() {
        UploadJob.RetryWindow window = new UploadJob.RetryWindow();
        window.failed("game", true, 1_000);
        assertTrue(window.deferred("game", JOB, "", 1_001));
        assertFalse(window.deferred("game", RECOVERY, "", 1_001));

        window.failed("game", true, 1_200);
        assertTrue(window.deferred("game", RECOVERY, "", 1_250));
        assertFalse(window.deferred("game", BUTTON, "", 1_250));
        assertFalse(window.deferred("next", FINISH, "", 1_250));
        assertFalse(window.deferred("game", JOB, "", 61_200));
    }

    @Test public void busyAndTerminalFailuresKeepTheirOwnRetryRules() {
        UploadJob.RetryWindow window = new UploadJob.RetryWindow();
        window.failed("game", false, 2_000);
        assertTrue(window.deferred("game", RECOVERY, "", 20_000));
        assertFalse(window.deferred("game", BUTTON, "", 2_001));
        assertFalse(window.deferred("game", JOB, "", 62_000));

        assertTrue(window.deferred("game", RECOVERY, "game", 400_000));
        assertTrue(window.deferred("game", JOB, "game", 400_000));
        assertFalse(window.deferred("game", BUTTON, "game", 400_000));
        assertFalse(window.deferred("next", FINISH, "game", 2_001));

        window.clear();
        assertFalse(window.deferred("game", FINISH, "", 2_001));
    }
}
