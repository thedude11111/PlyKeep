package org.dgtledger.mobile;

import android.app.Application;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.CountDownLatch;
import java.util.function.Consumer;

/** One serial owner for captures, commands and status. No Activity has to stay alive. */
public final class LedgerApp extends Application {
    final Handler main = new Handler(Looper.getMainLooper());
    final ExecutorService files = Executors.newSingleThreadExecutor();
    final CountDownLatch opened = new CountDownLatch(1);
    final ScreenCheck screen = new ScreenCheck();
    Handler journal;
    File database;
    PyObject mobile;
    PyObject ledger;
    volatile String state = "{}";
    volatile String fault = "";
    volatile String selected;
    volatile String notice = "";
    volatile int level = -1;
    volatile long sessionStarted;
    volatile long usbProgress;
    volatile boolean syncing;
    LiveSender live;
    private String scheduled = "";
    private Runnable onHalt;

    @Override public void onCreate() {
        super.onCreate();
        live = new LiveSender(this);
        database = new File(getNoBackupFilesDir(), "games.sqlite3");
        HandlerThread thread = new HandlerThread("DGT journal");
        thread.start();
        journal = new Handler(thread.getLooper());
        journal.post(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                mobile = Python.getInstance().getModule("mobile");
                ledger = mobile.callAttr("Ledger", database.getAbsolutePath());
                publish();
            } catch (RuntimeException | LinkageError unexpected) {
                failed(unexpected);
            } finally {
                opened.countDown();
            }
        });
        files.execute(() -> UploadJob.loadLive(this));
    }

    // Use only on the journal worker, including when registering a running service.
    void setHalt(Runnable callback) { onHalt = callback; }

    // This check must stay independent of the journal worker. A stalled file or
    // USB operation cannot be allowed to freeze a reassuring recording status.
    boolean stalled(long now) {
        long progress = usbProgress;
        return selected != null && progress > 0 && now - progress >= 5_000;
    }

    JSONObject recorderStatus(long now) throws JSONException {
        JSONObject s = new JSONObject(state);
        long started = sessionStarted;
        boolean late = stalled(now);
        JSONObject session = s.optJSONObject("session");
        if (started > 0 && session != null && "active".equals(session.optString("state"))) {
            long end = late ? usbProgress : now;
            session.put("seconds", Math.max(0L, (end - started) / 1000));
        }
        if (late) {
            s.put("confirmed_layout", false).put("dump_age", JSONObject.NULL);
        }
        return s.put("usb", selected != null).put("stalled", late);
    }

    void failed(Throwable cause) {
        if (!fault.isEmpty()) return;
        fault = "Recording stopped. Check phone storage, then close and reopen PlyKeep.";
        state = "{}";
        live.disconnected();
        if (BuildConfig.DEBUG) android.util.Log.e("LedgerBench", "Journal stopped", cause);
        if (onHalt != null) onHalt.run();
    }

    void publish() {
        if (!fault.isEmpty()) return;
        String updated = ledger.callAttr("state").toString();
        state = updated;
        // A mirror failure cannot turn a successfully journalled move into a recorder fault.
        if (live.wantsSnapshot()) {
            try {
                live.publish(ledger.callAttr("live").toString());
            } catch (RuntimeException | LinkageError unavailable) {
                // No heartbeat: the desktop will mark the old view stale and expire it.
            }
        }
        try {
            JSONObject data = new JSONObject(updated);
            String closed = data.optString("closed");
            if (!closed.isEmpty() && !closed.equals(scheduled)
                    && data.isNull("game_id") && !data.optBoolean("pending")
                    && data.optInt("draft") == 0) {
                // UploadJob backs off a failed disk write; later publications
                // must still have a chance to make this finish durable.
                if (UploadJob.queueFinished(this, closed)) scheduled = closed;
            }
        } catch (JSONException broken) {
            throw new IllegalStateException(broken);
        }
    }

    void command(String text, Consumer<String> reply) {
        journal.post(() -> {
            if (!fault.isEmpty()) {
                main.post(() -> reply.accept(error(fault)));
                return;
            }
            try {
                String result = ledger.callAttr("command", text).toString();
                publish();
                main.post(() -> reply.accept(result));
            } catch (RuntimeException e) {
                failed(e);
                main.post(() -> reply.accept(error(fault)));
            }
        });
    }

    static String error(String message) {
        return "{\"error\":" + JSONObject.quote(message) + "}";
    }

    /** Snapshot creation on a different connection cannot stall the reader during Wi-Fi I/O. */
    String snapshot(File file, boolean automatic, String previous) throws InterruptedException {
        opened.await();
        if (mobile == null || !fault.isEmpty()) throw new IllegalStateException();
        return mobile.callAttr("snapshot", database.getAbsolutePath(), file.getAbsolutePath(),
                automatic, previous).toString();
    }

    File destination() {
        return new File(getCacheDir(), "archive-" + java.util.UUID.randomUUID() + ".sqlite3");
    }
}
