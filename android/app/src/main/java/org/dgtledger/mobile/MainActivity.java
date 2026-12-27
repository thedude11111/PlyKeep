package org.dgtledger.mobile;

import android.Manifest;
import android.app.AlertDialog;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.WindowManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.UUID;

/** The interface can be discarded at any point. It never owns the USB connection. */
public final class MainActivity extends ComponentActivity {
    private static final String ORIGIN = "https://appassets.androidplatform.net";
    private static final int CREATE = 51, NOTIFY = 52, PAIR = 53, LAN = 54, LIVE = 55;
    private final String grant = BuildConfig.APPLICATION_ID + ".GRANT." + UUID.randomUUID();
    private LedgerApp app;
    private UsbManager manager;
    private WebView view;
    private String pending;
    private boolean visible, grantSeen, registered, keepScreen;
    private JSONArray devices = new JSONArray();
    private JSONArray unsupported = new JSONArray();
    private int exportId = -1;
    private boolean exportReviewed;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        app = (LedgerApp) getApplication();
        manager = getSystemService(UsbManager.class);
        if (saved != null) {
            exportId = saved.getInt("exportId", -1);
            exportReviewed = saved.getBoolean("exportReviewed");
        }
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            TextView message = new TextView(this);
            message.setPadding(64, 120, 64, 64);
            message.setText("Update Android System WebView and reopen PlyKeep to use this interface.");
            setContentView(message);
            return;
        }
        IntentFilter privateFilter = new IntentFilter(grant);
        IntentFilter changes = new IntentFilter(UsbManager.ACTION_USB_DEVICE_DETACHED);
        changes.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(result, privateFilter, RECEIVER_NOT_EXPORTED);
            registerReceiver(usbEvents, changes, RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(result, privateFilter);
            registerReceiver(usbEvents, changes);
        }
        registered = true;
        view = new WebView(this);
        view.setBackgroundColor(getColor(R.color.paper));
        android.widget.FrameLayout container = new android.widget.FrameLayout(this);
        container.addView(view);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            container.setOnApplyWindowInsetsListener((v, insets) -> {
                android.graphics.Insets system = insets.getInsets(android.view.WindowInsets.Type.systemBars()
                        | android.view.WindowInsets.Type.displayCutout() | android.view.WindowInsets.Type.ime());
                v.setPadding(system.left, system.top, system.right, system.bottom);
                return android.view.WindowInsets.CONSUMED;
            });
        }
        setContentView(container);
        WebViewAssetLoader assets = new WebViewAssetLoader.Builder()
                .addPathHandler("/assets/", new WebViewAssetLoader.AssetsPathHandler(this)).build();
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setAllowContentAccess(false);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setBlockNetworkLoads(true);
        view.getSettings().setDomStorageEnabled(false);
        view.getSettings().setGeolocationEnabled(false);
        view.setImportantForAutofill(WebView.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        view.setWebViewClient(new WebViewClient() {
            @Override public boolean onRenderProcessGone(WebView old, android.webkit.RenderProcessGoneDetail detail) {
                if (view == old) {
                    view = null;
                    container.removeView(old);
                    old.destroy();
                    recreate();
                }
                return true;
            }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                return true;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                Uri uri = r.getUrl();
                if (uri.toString().startsWith(ORIGIN + "/assets/") && uri.getPath() != null &&
                        uri.getPath().matches("/assets/(index\\.html|mobile\\.(js|css)|engine\\.js|review\\.js"
                                + "|notices/(plykeep|license|android|python-chess|stockfish)\\.txt"
                                + "|stockfish/stockfish-19-lite-single\\.(js|wasm)|pieces/[wb][KQRBNP]\\.svg)")) {
                    WebResourceResponse response = assets.shouldInterceptRequest(uri);
                    if (response != null) {
                        if (uri.getPath().endsWith(".wasm")) {
                            response.setMimeType("application/wasm");
                            response.setEncoding(null);
                        } else if (uri.getPath().endsWith(".js")) {
                            response.setMimeType("application/javascript");
                        }
                        return response;
                    }
                }
                return new WebResourceResponse("text/plain", "UTF-8", 403, "Local only",
                        Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
            }
        });
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(view, "Ledger", Collections.singleton(ORIGIN),
                    (v, message, origin, top, proxy) -> {
                        if (top && ORIGIN.equals(origin.toString())) handle(message.getData(), proxy);
                    });
        }
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() { back(); }
        });
        view.loadUrl(ORIGIN + "/assets/index.html");
    }

    private void back() {
        if (view == null) { finish(); return; }
        view.evaluateJavascript("typeof ledgerBack==='function' && ledgerBack()",
                handled -> { if (!"true".equals(handled)) moveTaskToBack(true); });
    }

    @Override protected void onSaveInstanceState(Bundle b) {
        super.onSaveInstanceState(b);
        b.putInt("exportId", exportId);
        b.putBoolean("exportReviewed", exportReviewed);
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        refresh();
    }
    @Override protected void onResume() {
        super.onResume();
        visible = true;
        if (view == null) return;
        view.onResume();
        refresh();
        app.level = CaptureService.battery(registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED)));
        checkPermission();
    }
    @Override protected void onPause() {
        visible = false;
        if (view != null) {
            suspendReview();
            view.onPause();
        }
        super.onPause();
    }
    @Override protected void onDestroy() {
        if (registered) { unregisterReceiver(result); unregisterReceiver(usbEvents); }
        if (view != null) {
            ((android.view.ViewGroup) view.getParent()).removeView(view);
            view.destroy();
            view = null;
        }
        super.onDestroy();
    }

    private void refresh() {
        JSONArray found = new JSONArray();
        unsupported = new JSONArray();
        try {
            for (UsbDevice device : BoardUsb.devices(manager)) {
                found.put(new JSONObject().put("key", BoardUsb.identity(device))
                        .put("name", BoardUsb.label(device)));
            }
            unsupported = new JSONArray(BoardUsb.unsupported(manager));
        } catch (JSONException | RuntimeException e) {
            app.notice = "USB unavailable. Unlock the phone and check your data cable.";
        }
        devices = found;
    }

    private final BroadcastReceiver usbEvents = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) {
            if (UsbManager.ACTION_USB_DEVICE_DETACHED.equals(i.getAction())) {
                UsbDevice device = i.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                if (device != null) BoardUsb.detached(device);
            }
            refresh();
        }
    };

    private final BroadcastReceiver result = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (grant.equals(intent.getAction())) { grantSeen = true; checkPermission(); }
        }
    };

    private void connect(String key) {
        if (!visible || pending != null || app.selected != null || !app.fault.isEmpty()) return;
        UsbDevice device = BoardUsb.resolve(manager, key);
        if (device == null) { refresh(); tell("Check the board and select it again."); return; }
        suspendReview();
        new AlertDialog.Builder(this).setTitle("Connect this DGT board?")
                .setMessage(BoardUsb.label(device) + "\n\nChoose only the device you just plugged in. "
                        + "Other accessories can use the same serial chip.")
                .setPositiveButton("Connect", (d, which) -> {
                    if (pending != null || app.selected != null) return;
                    pending = key;
                    grantSeen = false;
                    if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                            != PackageManager.PERMISSION_GRANTED)
                        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFY);
                    else requestUsb();
                }).setNegativeButton("Cancel", null).show();
    }

    private void requestUsb() {
        UsbDevice usb = BoardUsb.resolve(manager, pending);
        if (usb == null) { pending = null; refresh(); tell("Select the board again."); return; }
        if (!manager.hasPermission(usb)) {
            PendingIntent grantIntent = PendingIntent.getBroadcast(this, 0,
                    new Intent(grant).setPackage(getPackageName()),
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_ONE_SHOT | PendingIntent.FLAG_CANCEL_CURRENT);
            try { manager.requestPermission(usb, grantIntent); }
            catch (RuntimeException e) { pending = null; tell("Cannot request USB access. Reconnect."); }
        } else { grantSeen = true; checkPermission(); }
    }

    private void checkPermission() {
        if (pending == null || !visible || !grantSeen) return;
        String key = pending;
        pending = null;
        UsbDevice usb = BoardUsb.resolve(manager, key);
        if (usb == null || !manager.hasPermission(usb)) {
            app.notice = "USB access not granted. Reconnect and confirm the board.";
            return;
        }
        try {
            startForegroundService(new Intent(this, CaptureService.class).putExtra(CaptureService.DEVICE, key));
        } catch (RuntimeException e) {
            app.notice = "Android blocked background recording. Unlock and try again.";
        }
    }

    private void suspendReview() {
        if (view != null) view.evaluateJavascript("window.ledgerSuspend?.()", null);
    }

    private boolean reviewAllowed() {
        return visible && app.selected == null && pending == null && app.fault.isEmpty()
                && !ClockActivity.running(this);
    }

    private JSONObject status() throws JSONException {
        long now = SystemClock.elapsedRealtime();
        JSONObject s = app.recorderStatus(now);
        PowerManager pm = getSystemService(PowerManager.class);
        boolean limited = Build.VERSION.SDK_INT >= 33 && pm.isLowPowerStandbyEnabled()
                && (Build.VERSION.SDK_INT < 34 || !pm.isExemptFromLowPowerStandby());
        ScreenCheck.Report check = app.screen.last();
        if (check != null) {
            s.put("screenCheck", new JSONObject()
                    .put("duration", check.duration()).put("reads", check.reads())
                    .put("usbGap", check.usbGap()).put("sharing", check.sharing())
                    .put("replies", check.replies()).put("liveGap", check.liveGap())
                    .put("queued", check.queued()).put("receipts", check.receipts())
                    .put("confirmedIn", check.confirmedIn()).put("caughtUpAfter", check.caughtUpAfter())
                    .put("stopped", check.stopped()).put("batterySaver", check.batterySaver())
                    .put("meteredSaver", check.meteredSaver())
                    .put("blocked", check.blocked()));
        }
        return s.put("devices", devices).put("unsupported", unsupported).put("canReview", reviewAllowed())
                .put("version", BuildConfig.VERSION_NAME)
                .put("liveAge", app.live.replyAge(now))
                .put("unrestricted", pm.isIgnoringBatteryOptimizations(getPackageName()))
                .put("restricted", getSystemService(android.app.ActivityManager.class).isBackgroundRestricted())
                .put("clockRunning", ClockActivity.running(this))
                .put("battery", app.level).put("lowStandby", limited).put("stay", keepScreen)
                .put("availableMB", getFilesDir().getUsableSpace() / 1048576)
                .put("sync", UploadJob.status(app)).put("error", app.fault).put("notice", app.notice)
                .put("alerts", getSystemService(NotificationManager.class).areNotificationsEnabled())
                .put("hostCapable", getPackageManager().hasSystemFeature(PackageManager.FEATURE_USB_HOST));
    }

    private void handle(String text, JavaScriptReplyProxy proxy) {
        if (text == null || text.length() > 16384) return;
        int requestId = 0;
        try {
            JSONObject request = new JSONObject(text);
            String op = request.getString("op");
            int seq = request.getInt("seq");
            requestId = seq;
            JSONObject response = new JSONObject();
            switch (op) {
                case "state" -> response.put("value", status());
                case "refresh" -> refresh();
                case "connect" -> connect(request.getString("key"));
                case "disconnect" -> stopService(new Intent(this, CaptureService.class));
                case "clock" -> startActivity(new Intent(this, ClockActivity.class));
                case "clear" -> app.notice = "";
                case "copyCheck" -> {
                    ScreenCheck.Report check = app.screen.last();
                    if (!visible || check == null) {
                        response.put("error", "No completed screen-off check is available.");
                        break;
                    }
                    // Do not accept arbitrary WebView text or copy the recorder status.
                    getSystemService(ClipboardManager.class).setPrimaryClip(
                            ClipData.newPlainText("PlyKeep screen-off check", check.summary()));
                    if (Build.VERSION.SDK_INT < 33) tell("Screen-off summary copied.");
                }
                case "keep" -> {
                    keepScreen = !keepScreen;
                    if (keepScreen) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                }
                case "alerts" -> startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName()));
                case "batterySettings" -> {
                    if (visible) startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.fromParts("package", getPackageName(), null)));
                }
                case "pair" -> permissions(PAIR);
                case "forget" -> {
                    app.live.forgetting();
                    app.live.execute(() -> {
                        boolean cleared = UploadJob.forget(app);
                        app.main.post(() -> reply(proxy, seq, cleared ? "{}" :
                                LedgerApp.error("Could not save changes. Revoke this pairing on Windows.")));
                    });
                    return;
                }
                case "sync" -> permissions(LAN);
                case "liveOn" -> permissions(LIVE);
                case "liveOff" -> UploadJob.setLive(app, false);
                case "export" -> chooseFile(request.optInt("id", 0), request.optBoolean("analysed"));
                case "review" -> {
                    boolean cancel = "cancel".equals(request.optString("mode"));
                    if (!cancel && !reviewAllowed()) {
                        response.put("error", "Finish play, disconnect USB and pause the clock first.");
                        break;
                    }
                    app.command(text, value -> reply(proxy, seq, cancel || reviewAllowed() ? value :
                            LedgerApp.error("Review stopped. Return after play.")));
                    return;
                }
                case "game", "games", "players", "finish", "repair", "resume" -> {
                    app.command(text, value -> reply(proxy, seq, value));
                    return;
                }
                default -> response.put("error", "Unknown operation.");
            }
            reply(proxy, seq, response.toString());
        } catch (JSONException | RuntimeException e) {
            reply(proxy, requestId, LedgerApp.error("Could not complete that action. Try again."));
        }
    }

    private void reply(JavaScriptReplyProxy proxy, int seq, String value) {
        if (view != null && WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER))
            proxy.postMessage("{\"seq\":" + seq + ",\"result\":" + value + "}");
    }

    private void permissions(int kind) {
        if (kind == PAIR && checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, PAIR);
            return;
        }
        if (!UploadJob.permitted(this)) {
            requestPermissions(new String[]{Manifest.permission.ACCESS_LOCAL_NETWORK}, kind);
            return;
        }
        if (kind == PAIR) {
            new IntentIntegrator(this).setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
                    .setCaptureActivity(PairingActivity.class)
                    .setPrompt("Scan the code on your PlyKeep PC")
                    .setBeepEnabled(false).setOrientationLocked(false).initiateScan();
        } else if (kind == LIVE) {
            UploadJob.setLive(app, true);
        } else {
            try {
                JSONObject s = new JSONObject(app.state);
                if (s.optString("closed").isEmpty()) { tell("Finish a game first."); return; }
                if (!s.isNull("game_id") || s.optBoolean("pending") || s.optInt("draft") > 0) {
                    tell("Finish the current game first."); return;
                }
                if (app.syncing) tell("A transfer is already in progress.");
                else UploadJob.syncNow(app);
            } catch (JSONException e) { tell("Waiting for the recorder."); }
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code == NOTIFY) requestUsb();
        else if (code == PAIR || code == LAN || code == LIVE) {
            if (grants.length == 0 || grants[0] != PackageManager.PERMISSION_GRANTED)
                tell("Allow access for pairing in Settings. You can record offline.");
            else permissions(code);
        }
    }

    @Override protected void onActivityResult(int request, int status, Intent data) {
        super.onActivityResult(request, status, data);
        if (request == CREATE) {
            int id = exportId;
            exportId = -1;
            if (id >= 0 && status == RESULT_OK && data != null && data.getData() != null
                    && "content".equals(data.getData().getScheme())) export(data.getData(), id, exportReviewed);
            return;
        }
        IntentResult scanned = IntentIntegrator.parseActivityResult(request, status, data);
        if (scanned == null || scanned.getContents() == null) return;
        try {
            PhoneClient client = PhoneClient.parse(scanned.getContents());
            new AlertDialog.Builder(this).setTitle("Pair with " + client.host() + "?")
                    .setMessage("Check this address on your PC. Pairing sends your full history, "
                            + "including board readings, then new games over Wi-Fi. "
                            + "While USB is connected, your confirmed moves also appear live on this PC. "
                            + "You can turn Live board off in Sync settings. "
                            + "This replaces any previous PC pairing.")
                    .setPositiveButton("Pair", (d, which) -> UploadJob.pair(app, client,
                            error -> tell(error.isEmpty() ? "PC paired." : error)))
                    .setNegativeButton("Cancel", null).show();
        } catch (IllegalArgumentException e) {
            tell("Scan the code inside PlyKeep on your PC.");
        }
    }

    private void chooseFile(int id, boolean reviewed) {
        if (id < 0 || exportId >= 0) return;
        if (reviewed && (id == 0 || !reviewAllowed())) {
            tell("Finish play before exporting an analysis.");
            return;
        }
        exportId = id;
        exportReviewed = reviewed;
        Intent pick = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,
                        id == 0 ? "PlyKeep.sqlite3" : "Game-" + id + (reviewed ? "-review" : "") + ".pgn");
        try { startActivityForResult(pick, CREATE); }
        catch (RuntimeException e) { exportId = -1; tell("No compatible file picker."); }
    }

    private void export(Uri target, int id, boolean reviewed) {
        if (reviewed && (app.selected != null || pending != null || ClockActivity.running(this))) {
            tell("Export cancelled. Finish play first.");
            return;
        }
        if (id == 0) write(target, null);
        else app.command("{\"op\":\"pgn\",\"id\":" + id + ",\"analysed\":" + reviewed + "}", result -> {
            try {
                JSONObject json = new JSONObject(result);
                if (json.has("error")) tell(json.getString("error"));
                else write(target, json.getString("value").getBytes(StandardCharsets.UTF_8));
            } catch (JSONException e) { tell("Could not prepare PGN."); }
        });
    }

    private void write(Uri target, byte[] data) {
        app.files.execute(() -> {
            File source = app.destination();
            try {
                if (data == null) app.snapshot(source, false, "");
                // Pin the verified cache file before a slow document provider opens.
                long size = data == null ? source.length() : data.length;
                if (size < (data == null ? 512 : 1)) throw new IOException();
                boolean checked;
                try (InputStream in = data == null ? new FileInputStream(source) : new ByteArrayInputStream(data);
                     ParcelFileDescriptor file = getContentResolver().openFileDescriptor(target, "wt")) {
                    if (file == null) throw new IOException();
                    checked = ManualExport.write(in, size,
                            new ParcelFileDescriptor.AutoCloseOutputStream(file), file::getStatSize);
                }
                if (checked) tell(data == null ? "Full archive saved." : "PGN saved.");
                else tell("Export sent. Check the saved file before relying on it.");
            } catch (IOException | RuntimeException | InterruptedException e) {
                if (e instanceof InterruptedException) Thread.currentThread().interrupt();
                tell("Export failed. The phone still has the original. Check storage and try again.");
            } finally {
                if (source.isFile() && !source.delete()) source.deleteOnExit();
            }
        });
    }

    private void tell(String text) {
        app.main.post(() -> Toast.makeText(app, text, Toast.LENGTH_LONG).show());
    }
}
