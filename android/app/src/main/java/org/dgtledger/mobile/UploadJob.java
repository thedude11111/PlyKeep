package org.dgtledger.mobile;

import android.Manifest;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Build;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.net.Proxy;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

/** Upload closed scores from a single consistent snapshot. A server receipt acknowledges only
 * the uid seen inside that copy. A newer finish is left pending for the next job. */
public final class UploadJob extends JobService {
    private static final int JOB = 4706;
    private static final long FIRST_RETRY = ArchiveRetry.DELAY;
    private static final String WAITING = "Waiting for Wi-Fi and the paired PC.";
    private static volatile PhoneClient sending;
    private static final AtomicBoolean recoveryQueued = new AtomicBoolean();
    private static final RetryWindow retries = new RetryWindow();
    private static final ArchiveRetry.PendingWrite pendingWrite = new ArchiveRetry.PendingWrite();
    private static ArchiveRetry.Timer captureRetry;
    private Attempt active;
    enum Trigger { PAIR, FINISH, BUTTON, RECOVERY, JOB }

    private static SharedPreferences prefs(Context ctx) {
        // App sandbox only. Excluded from cloud backups and device transfer in the manifest.
        return ctx.getSharedPreferences("receiver", MODE_PRIVATE);
    }

    static boolean permitted(Context ctx) {
        return Build.VERSION.SDK_INT < 37 || ctx.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK)
                == PackageManager.PERMISSION_GRANTED;
    }

    static JSONObject status(LedgerApp app) throws JSONException {
        SharedPreferences p = prefs(app);
        return new JSONObject()
                .put("host", p.getString("host", ""))
                .put("message", p.getString("status", ""))
                .put("busy", app.syncing)
                .put("last", p.getLong("when", 0))
                .put("permission", permitted(app))
                .put("liveEnabled", app.live.enabled())
                .put("liveState", app.live.state())
                .put("pending", p.contains("pending"));
    }

    // Only the file worker reads pairing storage for the independent live sender.
    static void loadLive(LedgerApp app) {
        SharedPreferences p = prefs(app);
        String peer;
        boolean enabled;
        synchronized (UploadJob.class) {
            peer = p.getString("peer", "");
            enabled = p.getBoolean("liveEnabled", true);
        }
        app.live.configure(peer, enabled);
        app.journal.post(app::publish);
    }

    static void setLive(LedgerApp app, boolean enabled) {
        // Update the in-memory switch and queue its preference write immediately.
        // Neither a slow archive nor a best-effort stop can delay the user's choice.
        SharedPreferences p = prefs(app);
        if (!p.contains("peer")) return;
        app.live.setEnabled(enabled);
        p.edit().putBoolean("liveEnabled", enabled).apply();
        if (enabled) app.journal.post(app::publish);
    }

    static boolean forget(LedgerApp app) {
        app.live.forget();
        PhoneClient client;
        boolean saved;
        synchronized (UploadJob.class) {
            app.getSystemService(JobScheduler.class).cancel(JOB);
            client = sending;
            saved = prefs(app).edit().clear().commit();
            pendingWrite.clear();
        }
        if (client != null) client.cancel();
        return saved;
    }

    private static boolean wifi(NetworkCapabilities cap) {
        return cap != null && cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                && !cap.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)
                && !cap.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
    }

    private static boolean wifi(Context ctx, Network n) {
        if (n == null) return false;
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        Network active = cm.getActiveNetwork();
        NetworkCapabilities primary = active == null ? null : cm.getNetworkCapabilities(active);
        if (primary != null && primary.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return false;
        return wifi(cm.getNetworkCapabilities(n));
    }

    static NetworkRequest wifiRequest() {
        // A home router can be reachable even during an internet outage.
        return new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN).build();
    }

    // On a file worker only. Observe existing Wi-Fi without changing the phone's
    // default route, joining another network or requesting a cellular connection.
    static Network connectedWifi(ConnectivityManager cm, Network primary) {
        try {
            NetworkCapabilities cap = primary == null ? null : cm.getNetworkCapabilities(primary);
            if (wifi(cap)) return primary;
            if (cap != null && cap.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return null;
            ArrayBlockingQueue<Network> connected = new ArrayBlockingQueue<>(1);
            ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
                @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities available) {
                    if (wifi(available)) connected.offer(n);
                }
                @Override public void onLost(Network n) { connected.remove(n); }
            };
            cm.registerNetworkCallback(wifiRequest(), callback);
            try {
                return connected.poll(1500, TimeUnit.MILLISECONDS);
            } finally {
                cm.unregisterNetworkCallback(callback);
            }
        } catch (InterruptedException cancelled) {
            Thread.currentThread().interrupt();
        } catch (RuntimeException unavailable) {
            // Android can restrict network visibility or callback registrations.
        }
        return null;
    }

    static Network connectedWifi(Context ctx) {
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        return connectedWifi(cm, cm.getActiveNetwork());
    }

    static PhoneClient.Open open(Context ctx, Network n) {
        return url -> {
            if (!wifi(ctx, n)) throw new IOException("Use Wi-Fi.");
            return (HttpsURLConnection) n.openConnection(url, Proxy.NO_PROXY);
        };
    }

    static void pair(LedgerApp app, PhoneClient invite, Consumer<String> done) {
        if (app.syncing) { done.accept("Let the current transfer finish."); return; }
        app.syncing = true;
        app.files.execute(() -> {
            String problem;
            try {
                problem = pairOnWorker(app, invite);
            } catch (RuntimeException unavailable) {
                problem = "Could not check Wi-Fi. Check network permissions, then scan a new code.";
            }
            app.syncing = false;
            String message = problem;
            app.main.post(() -> done.accept(message));
        });
    }

    private static String pairOnWorker(LedgerApp app, PhoneClient invite) {
        if (!permitted(app)) return "Allow local network access, then scan a new code.";
        Network network = connectedWifi(app);
        if (!wifi(app, network)) return "Join the same Wi-Fi network as the PC.";
        try {
            PhoneClient client = invite.pair(open(app, network));
            synchronized (UploadJob.class) {
                app.getSystemService(JobScheduler.class).cancel(JOB);
                if (!prefs(app).edit().clear().putString("peer", client.encode())
                        .putString("host", client.host()).putString("status", "Paired. Ready for finished games.")
                        .putBoolean("liveEnabled", true)
                        .commit()) return "Could not save pairing. Check phone storage.";
                retries.clear();
                pendingWrite.clear();
            }
            app.live.configure(client.encode(), true);
            app.journal.post(() -> {
                try {
                    app.publish();
                    String cursor = new JSONObject(app.state).optString("closed");
                    if (!cursor.isEmpty()) queue(app, cursor, Trigger.PAIR);
                } catch (JSONException ignored) { /* The next update schedules it. */ }
            });
            return "";
        } catch (PhoneClient.Rejected refused) {
            return "Pairing code expired or already used. Show a new code on the PC.";
        } catch (SSLException e) {
            return "The PC certificate did not match. Check both clocks and scan a fresh code.";
        } catch (IOException | RuntimeException e) {
            return "Could not reach the receiver. Check the PC address, Wi-Fi and Windows Firewall.";
        }
    }

    static boolean queueFinished(LedgerApp app, String uid) {
        return queue(app, uid, Trigger.FINISH);
    }

    /** Persisted Wi-Fi jobs survive an app restart. Scheduling failure never halts capture. */
    private static synchronized boolean queue(LedgerApp app, String uid, Trigger trigger) {
        SharedPreferences p = prefs(app);
        if (uid.isEmpty() || !p.contains("peer")) return true;
        if (uid.equals(p.getString("ack", "")) && !p.contains("pending")) return true;
        if (trigger != Trigger.BUTTON && uid.equals(p.getString("refused", ""))) return true;
        String waiting = p.getString("pending", "");
        boolean newer = pendingWrite.needed(uid, waiting);
        if (!savePending(app, p, uid)) {
            retryLater(app);
            return false;
        }
        if (trigger == Trigger.FINISH && newer) app.screen.queued(uid, SystemClock.elapsedRealtime());
        if (!permitted(app)) {
            p.edit().putString("status", "Allow local network access, then tap Sync archive now.").apply();
            return true;
        }
        if (trigger == Trigger.BUTTON) p.edit().remove("refused").apply();
        boolean foreground = trigger == Trigger.FINISH && newer && app.selected != null;
        try {
            JobScheduler scheduler = app.getSystemService(JobScheduler.class);
            if (trigger != Trigger.PAIR && scheduler.getPendingJob(JOB) != null) return true;
            JobInfo.Builder info = new JobInfo.Builder(JOB, new ComponentName(app, UploadJob.class))
                    .setRequiredNetwork(wifiRequest())
                    .setPersisted(true)
                    .setBackoffCriteria(FIRST_RETRY, JobInfo.BACKOFF_POLICY_EXPONENTIAL);
            // Give the immediate transfer first use of the file worker. The persisted
            // job still runs after a failed transfer, a lost process or a disconnect.
            if (foreground) info.setMinimumLatency(FIRST_RETRY);
            if (scheduler.schedule(info.build()) != JobScheduler.RESULT_SUCCESS)
                throw new IllegalStateException();
            if (trigger == Trigger.PAIR || newer) p.edit().putString("status", WAITING).apply();
        } catch (RuntimeException unavailable) {
            p.edit().putString("status", "Android could not queue a transfer. Tap Sync archive now.").apply();
        } finally {
            // A previous pending job or a scheduler failure cannot delay this finish.
            if (foreground) postPending(app, Trigger.FINISH);
        }
        return true;
    }

    // Caller holds UploadJob.class. A failed write must not be mistaken for a
    // durable queue entry just because SharedPreferences already exposes it.
    private static boolean savePending(LedgerApp app, SharedPreferences p, String uid) {
        if (!pendingWrite.needed(uid, p.getString("pending", ""))) return true;
        long now = SystemClock.elapsedRealtime();
        if (pendingWrite.deferred(uid, now)) return false;
        boolean saved = p.edit().putString("pending", uid).remove("refused").commit();
        pendingWrite.completed(uid, saved, now);
        if (!saved) app.notice = "Check phone storage. Finished games could not be queued.";
        return saved;
    }

    private static synchronized void retryLater(LedgerApp app) {
        // A recovery event may arrive during an attempt or its cooldown. Keep
        // one timed fallback while capture is active, even with live sharing off.
        // Handler delays do not bypass Android's power or network restrictions.
        if (captureRetry == null) captureRetry = new ArchiveRetry.Timer(
                () -> app.selected != null && shouldRetry(app),
                (task, delay) -> app.main.postDelayed(task, delay),
                () -> resumePending(app));
        captureRetry.arm();
    }

    /** A restored Wi-Fi route, idle exit or a live acknowledgement can signal recovery. */
    static void resumePending(LedgerApp app) {
        if (app.selected != null && shouldRetry(app)) postPending(app, Trigger.RECOVERY);
    }

    private static void postPending(LedgerApp app, Trigger trigger) {
        SharedPreferences p = prefs(app);
        String peer = p.getString("peer", ""), cursor = p.getString("pending", "");
        if (peer.isEmpty() || cursor.isEmpty()) return;
        if (trigger == Trigger.RECOVERY && !recoveryQueued.compareAndSet(false, true)) return;
        // One serial worker for direct, manual and scheduled transfers. Recheck the
        // exact pairing and cursor there in case another attempt finished first.
        app.files.execute(() -> {
            try {
                sendPending(app, peer, cursor, trigger);
            } catch (RuntimeException unavailable) {
                app.notice = "Could not start the transfer. Your phone keeps the original.";
            } finally {
                if (trigger == Trigger.RECOVERY) recoveryQueued.set(false);
                retryLater(app);
            }
        });
    }

    /** A button press should not wait for Android's next background batch. Keep
     * the persistent job as a fallback if the app exits or Wi-Fi disappears.
     * Both paths share the file executor, pinned transport and receipt checks. */
    static void syncNow(LedgerApp app) {
        if (app.syncing) return;
        app.syncing = true;
        app.files.execute(() -> {
            SharedPreferences p = prefs(app);
            try {
                String peer, cursor;
                synchronized (UploadJob.class) {
                    peer = p.getString("peer", "");
                    if (peer.isEmpty()) return;
                    JSONObject state = new JSONObject(app.state);
                    cursor = state.optString("closed");
                    if (cursor.isEmpty() || !state.isNull("game_id") || state.optBoolean("pending")
                            || state.optInt("draft") > 0) {
                        p.edit().putString("status", "Finish the current game first.").apply();
                        return;
                    }
                    if (cursor.equals(p.getString("ack", "")) && !p.contains("pending")) {
                        p.edit().putString("status", "All finished games have been received.").apply();
                        return;
                    }
                    if (!queue(app, cursor, Trigger.BUTTON)) return;
                }
                sendPending(app, peer, cursor, Trigger.BUTTON);
            } catch (JSONException | RuntimeException e) {
                app.notice = "Could not start the transfer. Your phone keeps the original.";
            } finally {
                app.syncing = false;
                retryLater(app);
            }
        });
    }

    private static void sendPending(LedgerApp app, String peer, String cursor, Trigger trigger) {
        SharedPreferences p = prefs(app);
        if (!peer.equals(p.getString("peer", "")) || !cursor.equals(p.getString("pending", ""))
                || !permitted(app) || deferred(p, cursor, trigger)) return;
        synchronized (UploadJob.class) {
            if (!peer.equals(p.getString("peer", "")) || !cursor.equals(p.getString("pending", ""))) return;
            // Repair a failed disk write or missing scheduler fallback before
            // delivery. A still-pending job is reused, never replaced here.
            if (!queue(app, cursor, trigger)) return;
        }
        Network network = connectedWifi(app);
        if (!wifi(app, network)) {
            synchronized (UploadJob.class) {
                if (peer.equals(p.getString("peer", "")) && cursor.equals(p.getString("pending", "")))
                    p.edit().putString("status", "Waiting for Wi-Fi. The phone keeps your games.").apply();
            }
            return;
        }
        boolean retry = new Attempt().deliver(app, network, cursor);
        synchronized (UploadJob.class) {
            // Never cancel a later finish or another pairing.
            if (!retry && peer.equals(p.getString("peer", ""))
                    && (!p.contains("pending") || cursor.equals(p.getString("pending", "")))) {
                app.getSystemService(JobScheduler.class).cancel(JOB);
            }
        }
    }

    @Override public boolean onStartJob(JobParameters params) {
        LedgerApp app = (LedgerApp) getApplication();
        Attempt run = new Attempt();
        active = run;
        app.files.execute(() -> {
            boolean retry = run.scheduled(app, params.getNetwork());
            retryLater(app);
            app.main.post(() -> {
                if (active == run && !run.stopped) {
                    active = null;
                    // A newer finish may already be relying on this job for fallback.
                    jobFinished(params, retry || shouldRetry(app));
                }
            });
        });
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        Attempt run = active;
        if (run != null) {
            active = null;
            run.stopped = true;
            if (run.client != null) run.client.cancel();
        }
        return shouldRetry(this);
    }

    private static boolean shouldRetry(Context context) {
        SharedPreferences p = prefs(context);
        String uid = p.getString("pending", "");
        return p.contains("peer") && !uid.isEmpty()
                && !uid.equals(p.getString("refused", "")) && permitted(context);
    }

    // File worker only. A recovered link can bypass a transport failure once.
    // Keep a server's busy response on the normal retry schedule.
    static final class RetryWindow {
        private String last = "";
        private long retryAt, reconnectAt;

        void clear() { last = ""; }

        boolean deferred(String uid, Trigger trigger, String refused, long now) {
            if (trigger == Trigger.BUTTON) return false;
            if (uid.equals(refused)) return true;
            return uid.equals(last) && now < (trigger == Trigger.RECOVERY ? reconnectAt : retryAt);
        }

        void failed(String uid, boolean transport, long now) {
            boolean firstDrop = transport && (!uid.equals(last) || now >= retryAt);
            last = uid;
            retryAt = now + 15_000;
            reconnectAt = !transport ? now + FIRST_RETRY : firstDrop ? 0 : retryAt;
        }
    }

    private static boolean deferred(SharedPreferences p, String uid, Trigger trigger) {
        return retries.deferred(uid, trigger, p.getString("refused", ""), SystemClock.elapsedRealtime());
    }

    private static final class Attempt {
        volatile boolean stopped;
        volatile PhoneClient client;

        boolean scheduled(LedgerApp app, Network network) {
            try {
                SharedPreferences p = prefs(app);
                String uid = p.getString("pending", "");
                return !uid.isEmpty() && !deferred(p, uid, Trigger.JOB) && deliver(app, network, uid);
            } catch (RuntimeException unavailable) {
                // A lost network or permission must leave the persisted transfer pending.
                return true;
            }
        }

        boolean deliver(LedgerApp app, Network network, String uid) {
            SharedPreferences p = prefs(app);
            String peer = p.getString("peer", "");
            if (peer.isEmpty() || stopped || !p.contains("pending")) return false;
            if (!uid.equals(p.getString("pending", ""))) return true;
            synchronized (UploadJob.class) {
                if (!peer.equals(p.getString("peer", "")) || !uid.equals(p.getString("pending", "")))
                    return true;
                if (!savePending(app, p, uid)) return true;
            }
            if (!wifi(app, network)) return true;
            if (!permitted(app)) {
                p.edit().putString("status", "Allow local network access, then tap Sync archive now.").apply();
                return false;
            }
            File archive = app.destination();
            app.syncing = true;
            String message;
            boolean retry = true;
            boolean transport = false;
            try {
                // Only a verified receipt from this pairing can bound the next upload.
                // Pairing clears the cursor. Manual file exports always retain full history.
                String cursor = app.snapshot(archive, true, p.getString("ack", ""));
                if (cursor.isEmpty()) {
                    message = "A game is open. Transfer will wait until it ends.";
                } else {
                    client = PhoneClient.parse(peer);
                    synchronized (UploadJob.class) {
                        if (stopped || !peer.equals(p.getString("peer", ""))) return false;
                        // A game may finish while we copy. Its own handoff will include
                        // both scores. Never send a snapshot under a different cursor.
                        if (!uid.equals(cursor) || !uid.equals(p.getString("pending", ""))) return true;
                        sending = client;
                    }
                    JSONObject result = client.send(open(app, network), archive);
                    if (result.getInt("active") != 0
                            || result.getInt("imported") + result.getInt("skipped")
                            + result.getInt("conflicts") == 0)
                        throw new IOException("Expected a receipt for at least one completed game.");
                    int conflicts = result.getInt("conflicts");
                    String receipt = result.getInt("imported") + " new · " + result.getInt("skipped")
                            + " already on PC" + (conflicts == 0 ? "" :
                            " · " + conflicts + " different on PC. Originals kept.");
                    synchronized (UploadJob.class) {
                        if (stopped || !peer.equals(p.getString("peer", ""))) return false;
                        boolean newer = !cursor.equals(p.getString("pending", ""));
                        app.screen.receipt(cursor, SystemClock.elapsedRealtime());
                        SharedPreferences.Editor edit = p.edit().putString("ack", cursor)
                                .putLong("when", System.currentTimeMillis()).putString("status", receipt);
                        retries.clear();
                        if (!newer) edit.remove("pending").remove("refused");
                        return !edit.commit() || newer;
                    }
                }
            } catch (PhoneClient.Rejected e) {
                retry = e.status == 409 || e.status >= 500;
                message = switch (e.status) {
                    case 401, 403 -> "The PC no longer recognises this pairing. Scan a new code.";
                    case 409 -> "The PC is busy. Android will retry on Wi-Fi.";
                    case 422, 400 -> "Archive refused. Export a copy and check both versions.";
                    default -> "Transfer interrupted. Check free space on the PC and try again.";
                };
            } catch (SSLException e) {
                message = "Identity check failed. Check both clocks and scan a new pairing code.";
                retry = false;
            } catch (IOException e) {
                transport = true;
                message = "Receiver unavailable. Saved on this phone. Android will retry on Wi-Fi.";
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                message = WAITING;
            } catch (RuntimeException | JSONException e) {
                message = "Check storage and local network access. Your phone keeps the original.";
            } finally {
                sending = null;
                app.syncing = false;
                if (archive.isFile() && !archive.delete()) archive.deleteOnExit();
            }
            synchronized (UploadJob.class) {
                if (!stopped && peer.equals(p.getString("peer", ""))) {
                    if (!uid.equals(p.getString("pending", ""))) return true;
                    retries.failed(uid, transport, SystemClock.elapsedRealtime());
                    SharedPreferences.Editor edit = p.edit().putString("status", message);
                    if (!retry) edit.putString("refused", uid);
                    edit.apply();
                }
            }
            return retry;
        }
    }
}
