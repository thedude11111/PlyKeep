package org.dgtledger.mobile;

import android.net.Network;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.UUID;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.SSLException;

/** Ephemeral mirror. Its one worker never owns the journal, archive queue or UI. */
final class LiveSender {
    private static final long HEARTBEAT = 5_000;
    private static final long STALE = 15_000;
    private final LedgerApp app;
    private final ScheduledThreadPoolExecutor worker = new ScheduledThreadPoolExecutor(1, task -> {
        Thread thread = new Thread(task, "DGT live board");
        thread.setDaemon(true);
        return thread;
    });
    private ScheduledFuture<?> scheduled;
    private PhoneClient sending;
    private boolean enabled = true, connected, running, blocked;
    private boolean transportDown, retryOnFailure;
    private long acknowledged;
    private String peer = "", stream = "", latest = "", delivered = "", status = "pair";
    private long generation, pairing, sequence, projected, attempted, nextAttempt;
    private int failures;

    LiveSender(LedgerApp app) {
        this.app = app;
        worker.setRemoveOnCancelPolicy(true);
    }

    synchronized boolean enabled() { return enabled; }
    synchronized String state() {
        if (!enabled) return "off";
        if (peer.isEmpty()) return "pair";
        if (!UploadJob.permitted(app)) return "permission";
        if (!connected || app.selected == null) return "idle";
        long now = SystemClock.elapsedRealtime();
        if (app.stalled(now) || projected > 0 && now - projected > HEARTBEAT) return "offline";
        if ("live".equals(status) && now - acknowledged >= STALE) return "offline";
        if ("live".equals(status) && !latest.equals(delivered)) return "connecting";
        return status;
    }
    synchronized boolean wantsSnapshot() { return connected && enabled && !peer.isEmpty(); }

    synchronized long replyAge(long now) {
        return wantsSnapshot() && acknowledged > 0 ? Math.max(0, now - acknowledged) : -1;
    }

    // Wi-Fi can return during backoff. The delayed executor also uses uptime,
    // which can lag elapsed time after sleep. Keep refusals and freshness gates.
    synchronized void resumed() {
        if (!wantsSnapshot() || blocked || latest.isEmpty()) return;
        if (running) {
            retryOnFailure = true;
            return;
        }
        if (transportDown) {
            nextAttempt = Math.min(nextAttempt, attempted + 1_000);
        } else if (!"live".equals(status) || SystemClock.elapsedRealtime() - attempted < HEARTBEAT) {
            return;
        }
        cancelScheduled();
        schedule(); // If stale, the next journal publish will schedule it.
    }

    void execute(Runnable task) { worker.execute(task); }

    synchronized void forgetting() {
        pairing++;
        generation++;
        cancelScheduled();
        peer = "";
        latest = delivered = "";
        status = "pair";
    }

    // File/network worker only: cancellation must not wait on journal/UI.
    void configure(String paired, boolean on) {
        try {
            if (!paired.isEmpty()) PhoneClient.parse(paired);
        } catch (IllegalArgumentException damaged) {
            paired = "";
        }
        PhoneClient previous;
        synchronized (this) {
            previous = sending;
            sending = null;
            pairing++;
            generation++;
            cancelScheduled();
            if (!peer.equals(paired)) {
                stream = UUID.randomUUID().toString().replace("-", "");
                sequence = 0;
            }
            peer = paired;
            enabled = on;
            reset();
        }
        if (previous != null) previous.cancel();
    }

    // File worker only. Invalidates even a queued stopped message before credentials are cleared.
    void forget() { configure("", true); }

    synchronized void connected() {
        generation++;
        connected = true;
        cancelScheduled();
        reset();
    }

    private void reset() {
        latest = delivered = "";
        transportDown = retryOnFailure = false;
        acknowledged = 0;
        projected = attempted = nextAttempt = 0;
        failures = 0;
        blocked = false;
        status = !enabled ? "off" : peer.isEmpty() ? "pair" : "idle";
    }

    synchronized void publish(String snapshot) {
        if (!wantsSnapshot()) return;
        boolean changed = !latest.equals(snapshot);
        latest = snapshot;
        projected = SystemClock.elapsedRealtime();
        if (changed) advanceAfterChange();
        if (blocked && "permission".equals(status) && UploadJob.permitted(app)) {
            blocked = false;
            nextAttempt = 0;
        }
        if (changed || scheduled == null) schedule();
    }

    // After a long outage the PC may be back before our next idle retry.
    // A changed score can bring that retry forward to one heartbeat after
    // the last attempt. Keep busy, upgrade, permission and pairing limits.
    private void advanceAfterChange() {
        if ("offline".equals(status))
            nextAttempt = Math.min(nextAttempt, attempted + HEARTBEAT);
    }

    // Journal/UI safe: only in-memory invalidation; one bounded stop attempt runs on our worker.
    synchronized void disconnected() {
        stop();
        connected = false;
    }

    synchronized void setEnabled(boolean enable) {
        if (!enable) {
            stop();
            enabled = false;
            status = "off";
        } else {
            generation++;
            cancelScheduled();
            enabled = true;
            reset();
        }
    }

    private void stop() {
        generation++;
        cancelScheduled();
        String oldPeer = peer, oldStream = stream;
        long oldPairing = pairing, stopSequence = ++sequence;
        boolean attemptedBefore = attempted != 0;
        latest = delivered = "";
        projected = attempted = nextAttempt = 0;
        blocked = false;
        status = "idle";
        if (!oldPeer.isEmpty() && attemptedBefore) {
            worker.execute(() -> stopOnWorker(oldPeer, oldStream, oldPairing, stopSequence));
        }
    }

    private void stopOnWorker(String oldPeer, String oldStream, long oldPairing, long stopSequence) {
        PhoneClient client;
        synchronized (this) {
            if (pairing != oldPairing || connected && enabled || !peer.equals(oldPeer)) return;
            client = PhoneClient.parse(oldPeer);
            sending = client;
        }
        try {
            if (!UploadJob.permitted(app)) return;
            Network network = UploadJob.connectedWifi(app);
            if (network == null) return;
            JSONObject stopped = new JSONObject().put("phase", "stopped")
                    .put("moves", new org.json.JSONArray()).put("result", "*")
                    .put("stream", oldStream).put("seq", stopSequence);
            long started = SystemClock.elapsedRealtime();
            client.live(UploadJob.open(app, network), stopped, () -> {
                synchronized (this) {
                    return pairing == oldPairing && (!connected || !enabled)
                            && SystemClock.elapsedRealtime() - started <= HEARTBEAT;
                }
            });
        } catch (IOException | JSONException | RuntimeException ignored) {
            // The receiver also expires a silent sender. Recording never depends on this.
        } finally {
            synchronized (this) { if (sending == client) sending = null; }
        }
    }

    private void cancelScheduled() {
        if (scheduled != null) scheduled.cancel(false);
        scheduled = null;
    }

    private boolean fresh(long now) {
        return connected && enabled && !peer.isEmpty() && app.selected != null
                && app.fault.isEmpty() && !app.stalled(now) && projected > 0
                && now - projected <= HEARTBEAT;
    }

    private synchronized boolean current(long epoch, long pairingEpoch, String snapshot, long started) {
        long now = SystemClock.elapsedRealtime();
        return epoch == generation && pairingEpoch == pairing && snapshot.equals(latest)
                && fresh(now) && now - started <= HEARTBEAT;
    }

    private void schedule() {
        long now = SystemClock.elapsedRealtime();
        if (running || blocked || !fresh(now) || latest.isEmpty()) return;
        // Waiting five seconds is for a healthy, unchanged board. A failed
        // heartbeat needs the same quick retries as a failed move.
        boolean idle = failures == 0 && latest.equals(delivered);
        long due = Math.max(nextAttempt, idle ? attempted + HEARTBEAT : now);
        // A changed accepted score may move an existing heartbeat forward.
        cancelScheduled();
        scheduled = worker.schedule(this::send, Math.max(0, due - now), TimeUnit.MILLISECONDS);
    }

    private void send() {
        String snapshot, paired, session;
        long epoch, pairingEpoch, seq, started;
        PhoneClient client;
        synchronized (this) {
            scheduled = null;
            if (blocked || !fresh(SystemClock.elapsedRealtime()) || latest.isEmpty()) return;
            running = true;
            retryOnFailure = false;
            snapshot = latest;
            paired = peer;
            session = stream;
            epoch = generation;
            pairingEpoch = pairing;
            seq = ++sequence;
            attempted = SystemClock.elapsedRealtime();
            started = attempted;
            if (!"live".equals(status)) status = "connecting";
            client = PhoneClient.parse(paired);
            sending = client;
        }
        String outcome = "offline";
        boolean terminal = false;
        boolean connectionFailed = false, recovered = false, superseded = false;
        try {
            if (!UploadJob.permitted(app)) {
                outcome = "permission";
                terminal = true;
            } else {
                Network network = UploadJob.connectedWifi(app);
                if (network != null) {
                    synchronized (this) {
                        if (epoch != generation || pairingEpoch != pairing
                                || !fresh(SystemClock.elapsedRealtime())) return;
                    }
                    JSONObject payload = new JSONObject(snapshot).put("stream", session).put("seq", seq);
                    client.live(UploadJob.open(app, network), payload,
                            () -> current(epoch, pairingEpoch, snapshot, started));
                    outcome = "live";
                } else connectionFailed = true;
            }
        } catch (PhoneClient.Superseded obsolete) {
            superseded = true;
        } catch (PhoneClient.Rejected refused) {
            outcome = switch (refused.status) {
                case 401, 403 -> "pair";
                case 404 -> "upgrade";
                case 409 -> "busy";
                default -> "offline";
            };
            // The desktop can be upgraded while the board is still connected.
            terminal = "pair".equals(outcome);
        } catch (SSLException identity) {
            outcome = "pair";
            terminal = true;
        } catch (IOException | RuntimeException unavailable) {
            connectionFailed = true;
        } catch (JSONException invalid) {
            // Keep only the latest projection; no recording or persistent upload state is touched.
        } finally {
            synchronized (this) {
                if (sending == client) sending = null;
                running = false;
                if ("live".equals(outcome) && !current(epoch, pairingEpoch, snapshot, started))
                    superseded = true;
                if (epoch == generation && pairingEpoch == pairing && superseded) {
                    // A new projection is ready; replacing an old request is not an outage.
                    nextAttempt = 0;
                } else if (epoch == generation && pairingEpoch == pairing) {
                    status = outcome;
                    blocked = terminal;
                    recovered = transportDown && "live".equals(outcome);
                    transportDown = connectionFailed;
                    if ("live".equals(outcome)) {
                        delivered = snapshot;
                        acknowledged = SystemClock.elapsedRealtime();
                        app.screen.acknowledged(acknowledged);
                        failures = 0;
                        nextAttempt = 0;
                    } else {
                        // Two brief outages should recover inside the desktop's
                        // 15-second freshness window. Back off on longer outages.
                        failures = Math.min(failures + 1, 6);
                        long delay = "upgrade".equals(outcome) ? 30_000
                                : "busy".equals(outcome) ? HEARTBEAT
                                : Math.min(30_000, 1_000L << (failures - 1));
                        nextAttempt = SystemClock.elapsedRealtime() + delay;
                        if (!latest.equals(snapshot)) advanceAfterChange();
                        if (connectionFailed && retryOnFailure)
                            nextAttempt = Math.min(nextAttempt, attempted + 1_000);
                    }
                }
                schedule();
            }
        }
        if (recovered) UploadJob.resumePending(app);
    }
}
