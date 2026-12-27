package org.dgtledger.mobile;

import java.util.ArrayDeque;
import java.util.Queue;
import org.junit.Test;
import static org.junit.Assert.*;

public final class CaptureRetryTest {
    @Test public void failedCommitMustBeRetriedEvenWhenMemoryAlreadyMatches() {
        ArchiveRetry.PendingWrite write = new ArchiveRetry.PendingWrite();
        assertTrue(write.needed("game", ""));
        write.completed("game", false, 1_000);
        // SharedPreferences exposes this value even though commit returned false.
        assertTrue(write.needed("game", "game"));
        for (long now = 1_001; now < 61_000; now += 400)
            assertTrue(write.deferred("game", now));
        assertFalse(write.deferred("game", 61_000));
        write.completed("game", true, 61_000);
        assertFalse(write.needed("game", "game"));
    }

    @Test public void newerFinishDoesNotInheritFailedWriteOrOverwriteItsBackoff() {
        ArchiveRetry.PendingWrite write = new ArchiveRetry.PendingWrite();
        write.completed("old", false, 1_000);
        assertTrue(write.needed("new", "old"));
        assertFalse(write.deferred("new", 1_001));
        write.completed("new", false, 1_001);
        assertTrue(write.needed("new", "new"));
        assertTrue(write.deferred("new", 61_000));
        assertFalse(write.deferred("new", 61_001));
        write.clear();
        assertFalse(write.needed("new", "new"));
        assertFalse(write.deferred("new", 1_002));
    }

    @Test public void noRecoveryEventIsNeededAfterTwoFailedTransfers() {
        Fixture fixture = new Fixture();
        // A dropped transfer arms the timer. Wi-Fi and screen emit no events;
        // live sharing can remain off throughout this sequence.
        fixture.timer.arm();
        for (int i = 0; i < 50; i++) fixture.timer.arm();
        assertEquals(1, fixture.tasks.size());
        fixture.fire();
        assertEquals(1, fixture.attempts);
        assertEquals(1, fixture.tasks.size());
        fixture.fire();
        assertEquals(2, fixture.attempts);
        fixture.receivedOnAttempt = 3;
        fixture.fire();
        assertEquals(3, fixture.attempts);
        assertFalse(fixture.pending);
        assertTrue(fixture.tasks.isEmpty());
    }

    @Test public void queuedRetryStopsAfterDisconnectReceiptRefusalOrPermissionLoss() {
        for (int stop = 0; stop < 4; stop++) {
            Fixture fixture = new Fixture();
            fixture.timer.arm();
            switch (stop) {
                case 0 -> fixture.capture = false;
                case 1 -> fixture.pending = false;
                case 2 -> fixture.refused = true;
                case 3 -> fixture.permission = false;
            }
            fixture.fire();
            fixture.timer.arm();
            assertEquals(0, fixture.attempts);
            assertTrue(fixture.tasks.isEmpty());
        }
    }

    @Test public void rejectedHandlerPostDoesNotLatchTheRetry() {
        Fixture fixture = new Fixture();
        fixture.acceptPost = false;
        fixture.timer.arm();
        assertTrue(fixture.tasks.isEmpty());
        fixture.acceptPost = true;
        fixture.timer.arm();
        assertEquals(1, fixture.tasks.size());
    }

    @Test public void busyCooldownIsNotAcceleratedByRepeatedArmCalls() {
        Fixture fixture = new Fixture();
        fixture.timer.arm();
        for (int i = 0; i < 100; i++) fixture.timer.arm();
        assertEquals(ArchiveRetry.DELAY, fixture.delay);
        assertEquals(0, fixture.attempts);
        assertEquals(1, fixture.tasks.size());
    }

    private static final class Fixture {
        final Queue<Runnable> tasks = new ArrayDeque<>();
        boolean capture = true, pending = true, permission = true, refused;
        boolean acceptPost = true;
        int attempts, receivedOnAttempt = Integer.MAX_VALUE;
        long delay;
        final ArchiveRetry.Timer timer = new ArchiveRetry.Timer(
                () -> capture && pending && permission && !refused,
                (task, wait) -> {
                    delay = wait;
                    if (acceptPost) tasks.add(task);
                    return acceptPost;
                }, this::transfer);

        void transfer() {
            attempts++;
            if (attempts == receivedOnAttempt) pending = false;
            // Mirrors completion on the serial file worker, not a screen event.
            timer.arm();
        }

        void fire() { tasks.remove().run(); }
    }
}
