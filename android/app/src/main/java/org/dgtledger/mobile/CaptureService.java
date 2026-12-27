package org.dgtledger.mobile;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.BatteryManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;

/** Android owns power and permission. Only the journal worker mutates the USB session. */
public final class CaptureService extends Service {
    static final String DEVICE = "attachment";
    private static final int ONGOING = 120, PROBLEM = 121, LOW = 122;
    private static final String CAPTURE = "usb_capture", WARNINGS = "usb_warnings";
    private LedgerApp app;
    private UsbManager manager;
    private NotificationManager notices;
    private ConnectivityManager networks;
    private PowerManager.WakeLock wake;
    private long renewed, published, sampled;
    private volatile boolean external;
    private boolean wasExternal;
    private int sampledLevel = -1;
    private String selected, previous = "";
    private boolean delayed;
    private int warned;
    private volatile boolean stopping;
    private BoardUsb port;
    private BoardSession session;

    @Override public void onCreate() {
        super.onCreate();
        app = (LedgerApp) getApplication();
        manager = getSystemService(UsbManager.class);
        notices = getSystemService(NotificationManager.class);
        notices.createNotificationChannel(new NotificationChannel(CAPTURE, "USB recording",
                NotificationManager.IMPORTANCE_LOW));
        notices.createNotificationChannel(new NotificationChannel(WARNINGS, "Board and battery alerts",
                NotificationManager.IMPORTANCE_DEFAULT));
        wake = getSystemService(PowerManager.class).newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK, "DGT:USB");
        wake.setReferenceCounted(false);
        IntentFilter filter = new IntentFilter(Intent.ACTION_BATTERY_CHANGED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        filter.addAction(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        filter.addAction(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED);
        filter.addAction(ConnectivityManager.ACTION_RESTRICT_BACKGROUND_CHANGED);
        filter.addAction(PowerManager.ACTION_DEVICE_IDLE_MODE_CHANGED);
        if (Build.VERSION.SDK_INT >= 33)
            filter.addAction(PowerManager.ACTION_DEVICE_LIGHT_IDLE_MODE_CHANGED);
        Intent initial = Build.VERSION.SDK_INT >= 33
                ? registerReceiver(events, filter, RECEIVER_NOT_EXPORTED)
                : registerReceiver(events, filter);
        if (initial != null) updatePower(initial);
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        if (selected != null) return START_NOT_STICKY;
        selected = intent == null ? null : intent.getStringExtra(DEVICE);
        UsbDevice usb = BoardUsb.resolve(manager, selected);
        if (usb == null || !manager.hasPermission(usb)) {
            app.notice = "Board permission changed. Unlock the phone and reconnect.";
            stopSelf();
            return START_NOT_STICKY;
        }
        try {
            Notification opening = note("Connecting to the board…", false);
            if (Build.VERSION.SDK_INT >= 29)
                startForeground(ONGOING, opening, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
            else startForeground(ONGOING, opening);
            notices.cancel(PROBLEM);
            app.usbProgress = SystemClock.elapsedRealtime();
            app.selected = selected;
            app.notice = "";
            hold();
            watchWifi();
            app.main.postDelayed(watch, 1_000);
            app.journal.post(this::begin);
        } catch (RuntimeException e) {
            app.notice = "Android could not start USB capture. Unlock and reconnect the board.";
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    private void hold() {
        renewed = SystemClock.elapsedRealtime();
        wake.acquire(20L * 60 * 1000);
    }

    // Passively observe the existing Wi-Fi. Keep registration and teardown
    // independent of the USB worker. Transport failures still have timed retries.
    private void watchWifi() {
        try {
            ConnectivityManager manager = getSystemService(ConnectivityManager.class);
            manager.registerNetworkCallback(UploadJob.wifiRequest(), wifi, app.main);
            networks = manager;
        } catch (RuntimeException unavailable) {
            // A denied callback must never prevent offline recording.
        }
    }

    private final ConnectivityManager.NetworkCallback wifi = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network network) {
            // From API 29 the initial blocked status follows availability.
            if (Build.VERSION.SDK_INT < 29) checkTransfers();
        }

        @Override public void onBlockedStatusChanged(Network network, boolean blocked) {
            if (stopping) return;
            if (blocked) app.screen.wifiBlocked();
            else checkTransfers();
        }
    };

    private void checkTransfers() {
        if (stopping || app.selected == null) return;
        app.live.resumed();
        // A player may keep sharing off or lose Wi-Fi only during the upload.
        // Recheck the pending receipt even if no live heartbeat was missed.
        UploadJob.resumePending(app);
    }

    private void startScreenCheck(long now) {
        app.screen.begin(now, app.live.wantsSnapshot());
        // Never put extra network queries in the USB journal's critical path.
        app.main.post(this::sampleRestrictions);
    }

    private void sampleRestrictions() {
        if (stopping) return;
        try {
            boolean saver = getSystemService(PowerManager.class).isPowerSaveMode();
            app.screen.observePower(saver, false);
            ConnectivityManager cm = getSystemService(ConnectivityManager.class);
            if (cm.getRestrictBackgroundStatus() != ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED)
                return;
            Network active = cm.getActiveNetwork();
            NetworkCapabilities caps = active == null ? null : cm.getNetworkCapabilities(active);
            if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                    && !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED))
                app.screen.observePower(false, true);
        } catch (RuntimeException unavailable) {
            // These are contextual hints. A failed query must never stop capture.
        }
    }

    private void begin() {
        if (stopping) return;
        if (!app.fault.isEmpty()) { terminate(app.fault); return; }
        app.setHalt(() -> terminate(app.fault));
        try {
            port = BoardUsb.open(manager, selected,
                    bytes -> app.journal.post(() -> read(bytes)),
                    error -> app.journal.post(() -> terminate("USB disconnected. Reconnect while unlocked.")));
            session = new BoardSession(app.ledger, port::write);
            session.start();
            app.sessionStarted = SystemClock.elapsedRealtime();
            app.live.connected();
            if (!getSystemService(PowerManager.class).isInteractive())
                startScreenCheck(app.sessionStarted);
            logPower("start", app.sessionStarted);
            tick.run();
        } catch (IOException e) {
            terminate("Could not open this board. Check the cable and USB permission.");
        } catch (RuntimeException e) {
            app.failed(e);
        }
    }

    private void read(byte[] bytes) {
        // The worker drains reads posted before a normal stop. release() clears
        // the session in queue order, before any callbacks that arrive too late.
        if (session == null) return;
        try {
            warn(session.accept(bytes));
            app.screen.usb(SystemClock.elapsedRealtime());
        } catch (IOException e) {
            terminate("USB interrupted. Check the cable and last move.");
        } catch (RuntimeException e) {
            app.failed(e);
        }
    }

    private void updatePower(Intent intent) {
        app.level = battery(intent);
        external = intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
    }

    // Journal changes and coarse progress, never a per-tick write. Use elapsed
    // real time so a locked screen and wall clock changes cannot skew duration.
    private void logPower(String event, long now) {
        if (app.sessionStarted == 0) return;
        sampled = now;
        sampledLevel = app.level;
        wasExternal = external;
        app.ledger.callAttr("power", event, (now - app.sessionStarted) / 1000L,
                sampledLevel, wasExternal);
    }

    // Only the main thread owns the ongoing notification and watchdog. The
    // journal may be stuck, so don't call Python or wait for a USB reply here.
    private final Runnable watch = new Runnable() {
        @Override public void run() {
            if (stopping || !selected.equals(app.selected)) return;
            if (!delayed && app.stalled(SystemClock.elapsedRealtime())) {
                delayed = true;
                previous = "";
                notifyIfAllowed(ONGOING, "Recorder not responding. Pause play.");
                warn("Recorder delayed. Pause play and check the last move.");
            }
            app.main.postDelayed(this, 1_000);
        }
    };

    private void show(String line, boolean attention) {
        if (stopping || !selected.equals(app.selected) || app.stalled(SystemClock.elapsedRealtime())) return;
        delayed = false;
        if (!line.equals(previous)) {
            if (attention) warn(line);
            notifyIfAllowed(ONGOING, line);
            previous = line;
        }
    }

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            if (stopping || session == null) return;
            long now = SystemClock.elapsedRealtime();
            try {
                if (now - renewed > 10L * 60 * 1000 || !wake.isHeld()) hold();
                warn(session.poll());
                if (now - published >= 400 || published == 0) {
                    published = now;
                    if (app.level != sampledLevel || external != wasExternal || now - sampled >= 300_000)
                        logPower("sample", now);
                    app.publish();
                    JSONObject state = new JSONObject(app.state);
                    if (state.optBoolean("confirmed_layout") && state.optDouble("dump_age", 99) <= 5)
                        session.fresh();
                    String line = switch (state.optString("phase")) {
                        case "recording" -> "Recording · " + state.optInt("plies") + " half-moves";
                        case "ready" -> "Ready for the first move";
                        case "saved" -> "Game saved · Reset the pieces to play again";
                        case "setup" -> "Set the starting position";
                        case "attention" -> "Check the board position";
                        case "result" -> "Checking the result signal";
                        default -> "Waiting for a complete board reading";
                    };
                    if (state.optDouble("dump_age", 0) > 5) line = "Waiting for a fresh reading";
                    String status = line;
                    boolean attention = "attention".equals(state.optString("phase"));
                    app.usbProgress = now;
                    app.main.post(() -> show(status, attention));
                }
                if (!stopping) app.journal.postDelayed(this, 75);
            } catch (IOException e) {
                terminate("No reliable USB data. Check the board and reconnect while unlocked.");
            } catch (JSONException | RuntimeException e) {
                app.failed(e);
            }
        }
    };

    private void warn(String text) {
        if (text.isEmpty()) return;
        app.notice = text;
        notifyIfAllowed(PROBLEM, text);
    }

    private void notifyIfAllowed(int id, String text) {
        if (Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            return;
        try { notices.notify(id, note(text, id != ONGOING)); }
        catch (SecurityException ignored) { /* Revocation must not stop the journal. */ }
    }

    private Notification note(String text, boolean alert) {
        Intent intent = new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent open = PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, alert ? WARNINGS : CAPTURE)
                .setContentTitle(alert ? "PlyKeep · Check the recorder" : "PlyKeep")
                .setSmallIcon(R.drawable.rook)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(open)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setShowWhen(alert).setOngoing(!alert).setAutoCancel(alert).setOnlyAlertOnce(!alert)
                .build();
    }

    // Stop in queue order after the serial callback which reported an error.
    private void terminate(String reason) {
        if (stopping) return;
        stopping = true;
        if (!reason.isEmpty()) warn(reason);
        release(reason);
        app.main.post(this::stopSelf);
    }

    private void release(String reason) {
        app.screen.end(SystemClock.elapsedRealtime(), true);
        app.live.disconnected();
        app.journal.removeCallbacks(tick);
        app.setHalt(null);
        if (port != null) { port.close(); port = null; }
        if (session != null && app.fault.isEmpty()) {
            try {
                session.end(reason);
                logPower(reason.isEmpty() ? "stop" : "lost", SystemClock.elapsedRealtime());
                app.publish();
            } catch (RuntimeException e) {
                app.failed(e);
            }
        }
        session = null;
        app.sessionStarted = 0;
        if (wake.isHeld()) wake.release();
        if (selected != null && selected.equals(app.selected)) {
            app.selected = null;
            app.usbProgress = 0;
        }
    }

    @Override public void onDestroy() {
        app.live.disconnected();
        if (networks != null) {
            try { networks.unregisterNetworkCallback(wifi); }
            catch (RuntimeException ignored) { /* The service is already stopping. */ }
            networks = null;
        }
        app.main.removeCallbacks(watch);
        unregisterReceiver(events);
        stopForeground(STOP_FOREGROUND_REMOVE);
        if (!stopping) {
            stopping = true;
            app.journal.post(() -> release(""));
        }
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    static int battery(Intent i) {
        if (i == null) return -1;
        int level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
        int scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
        return level < 0 || scale < 1 ? -1 : Math.min(100, 100 * level / scale);
    }

    private final BroadcastReceiver events = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (UsbManager.ACTION_USB_DEVICE_DETACHED.equals(intent.getAction())) {
                UsbDevice device = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                if (device == null) return;
                boolean ours = BoardUsb.identity(device).equals(selected);
                BoardUsb.detached(device);
                if (ours || (selected != null && BoardUsb.resolve(manager, selected) == null)) {
                    app.live.disconnected();
                    app.journal.post(() -> terminate("Board unplugged. Unlock, reconnect and check the last move."));
                }
            } else if (Intent.ACTION_SCREEN_OFF.equals(intent.getAction())) {
                if (!stopping && app.sessionStarted > 0)
                    startScreenCheck(SystemClock.elapsedRealtime());
            } else if (PowerManager.ACTION_POWER_SAVE_MODE_CHANGED.equals(intent.getAction())
                    || ConnectivityManager.ACTION_RESTRICT_BACKGROUND_CHANGED.equals(intent.getAction())) {
                sampleRestrictions();
            } else if (Intent.ACTION_SCREEN_ON.equals(intent.getAction())) {
                app.screen.end(SystemClock.elapsedRealtime());
                checkTransfers();
            } else if (PowerManager.ACTION_DEVICE_IDLE_MODE_CHANGED.equals(intent.getAction())
                    || Build.VERSION.SDK_INT >= 33 &&
                    PowerManager.ACTION_DEVICE_LIGHT_IDLE_MODE_CHANGED.equals(intent.getAction())) {
                PowerManager pm = getSystemService(PowerManager.class);
                if (!pm.isDeviceIdleMode()
                        && (Build.VERSION.SDK_INT < 33 || !pm.isDeviceLightIdleMode())) checkTransfers();
            } else if (Intent.ACTION_BATTERY_CHANGED.equals(intent.getAction())) {
                updatePower(intent);
                int band = app.level < 0 || app.level > 20 ? 0 : app.level > 10 ? 1 : 2;
                if (band > warned) notifyIfAllowed(LOW, "Phone at " + app.level +
                        "%. Save your game before USB power stops.");
                warned = band;
            }
        }
    };
}
