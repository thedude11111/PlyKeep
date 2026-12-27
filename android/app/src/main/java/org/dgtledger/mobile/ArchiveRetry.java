package org.dgtledger.mobile;

import java.util.function.BooleanSupplier;

/** Process-local guards; the persisted Android job remains the restart fallback. */
final class ArchiveRetry {
    static final long DELAY = 60_000;

    /** commit(false) still changes SharedPreferences in memory. Remember that a
     * matching value needs another disk write, without retrying every board tick. */
    static final class PendingWrite {
        private String unsaved = "";
        private long retryAt;

        boolean needed(String uid, String pending) {
            return !uid.equals(pending) || unsaved(uid);
        }

        boolean unsaved(String uid) { return !uid.isEmpty() && uid.equals(unsaved); }

        boolean deferred(String uid, long now) {
            return unsaved(uid) && now < retryAt;
        }

        void completed(String uid, boolean saved, long now) {
            unsaved = saved ? "" : uid;
            retryAt = now + DELAY;
        }

        void clear() { unsaved = ""; }
    }

    /** One delayed check, using the capture service's existing execution window.
     * No alarm or wake lock; the callback stops when eligibility is lost. */
    static final class Timer {
        interface Later { boolean post(Runnable task, long delay); }

        private final BooleanSupplier eligible;
        private final Later later;
        private final Runnable retry;
        private boolean queued;

        Timer(BooleanSupplier eligible, Later later, Runnable retry) {
            this.eligible = eligible;
            this.later = later;
            this.retry = retry;
        }

        synchronized void arm() {
            if (queued || !eligible.getAsBoolean()) return;
            queued = true;
            if (!later.post(this::fire, DELAY)) queued = false;
        }

        private void fire() {
            synchronized (this) { queued = false; }
            if (eligible.getAsBoolean()) retry.run();
        }
    }
}
