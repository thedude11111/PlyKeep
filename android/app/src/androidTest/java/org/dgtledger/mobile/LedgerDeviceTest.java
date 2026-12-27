package org.dgtledger.mobile;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.SystemClock;

import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import com.chaquo.python.PyObject;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.lang.reflect.Field;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.Assert.*;
import static org.junit.Assume.assumeTrue;

/** Runs only in a separate bench APK. No USB permission or production test hooks. */
@RunWith(AndroidJUnit4.class)
public class LedgerDeviceTest {
    private static final String START =
            "rnbqkbnrpppppppp................................PPPPPPPPRNBQKBNR";
    private static final String[] LINE = {"e2e4","e7e5","f1c4","b8c6","d1h5","g8f6","h5f7"};
    private LedgerApp app;

    @Before public void setup() throws Exception {
        app = (LedgerApp) InstrumentationRegistry.getInstrumentation()
                .getTargetContext().getApplicationContext();
        assertTrue(BuildConfig.DEBUG && app.getPackageName().endsWith(".bench"));
        assertTrue(app.opened.await(25, TimeUnit.SECONDS));
        assertEquals("", app.fault);
        assertNotNull(app.ledger);
    }

    private static JSONObject state(PyObject ledger) throws Exception {
        return new JSONObject(ledger.callAttr("state").toString());
    }

    private static JSONObject call(PyObject ledger, String op) throws Exception {
        JSONObject result = new JSONObject(ledger.callAttr("command", op).toString());
        assertFalse(result.optString("error"), result.has("error"));
        return result;
    }

    private static byte[] dump(String cells) {
        byte[] data = new byte[67];
        data[0] = (byte) 0x86;
        data[2] = 67;
        for (int i = 0; i < 64; i++) data[i+3] = (byte) ".PRNBKQprnbkq".indexOf(cells.charAt(i));
        return data;
    }

    private static int square(String move, int offset) {
        return (56 - move.charAt(offset+1)) * 8 + (move.charAt(offset) - 97);
    }

    private static String apply(String position, String move) {
        char[] cells = position.toCharArray();
        int from = square(move, 0);
        cells[square(move, 2)] = cells[from];
        cells[from] = '.';
        return new String(cells);
    }

    private static void start(BoardSession link, PyObject ledger, List<Integer> sent,
                              String cells) throws Exception {
        link.start();
        link.accept(new byte[]{(byte)0x93,0,5,4,2});
        link.accept(dump(START));
        SystemClock.sleep(170);
        link.poll();
        SystemClock.sleep(690);
        assertEquals("syncing", state(ledger).getString("phase"));
        link.poll();
        assertEquals(Arrays.asList(0x4d,0x44,0x42),sent);
        byte[] fresh = dump(cells);
        link.accept(Arrays.copyOf(fresh, 17));
        link.accept(Arrays.copyOfRange(fresh, 17, 67));
        assertEquals("4.02", state(ledger).getString("firmware"));
    }

    @Test public void stalledJournalCannotClaimLiveReadingsOnTheMainThread() throws Exception {
        String saved = app.state;
        assertNull(app.selected);
        CountDownLatch waiting = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        app.journal.post(() -> {
            waiting.countDown();
            try { resume.await(4, TimeUnit.SECONDS); }
            catch (InterruptedException cancelled) { Thread.currentThread().interrupt(); }
        });
        try {
            assertTrue(waiting.await(2, TimeUnit.SECONDS));
            app.selected = "bench";
            app.sessionStarted = 4000L;
            app.usbProgress = 11000L;
            app.state = new JSONObject().put("confirmed_layout", true).put("dump_age", 0)
                    .put("session", new JSONObject().put("state", "active")).toString();
            assertFalse(app.recorderStatus(15999L).getBoolean("stalled"));
            FutureTask<JSONObject> status = new FutureTask<>(() -> app.recorderStatus(16000L));
            app.main.post(status);
            JSONObject stale = status.get(2, TimeUnit.SECONDS);
            assertTrue(stale.getBoolean("stalled"));
            assertFalse(stale.getBoolean("confirmed_layout"));
            assertTrue(stale.isNull("dump_age"));
            assertEquals(7, stale.getJSONObject("session").getLong("seconds"));
            app.usbProgress = 16000L;
            assertFalse(app.recorderStatus(16001L).getBoolean("stalled"));
        } finally {
            app.selected = null;
            app.usbProgress = app.sessionStarted = 0L;
            app.state = saved;
            resume.countDown();
        }
        assertFalse(app.recorderStatus(40000L).getBoolean("stalled"));
    }

    @Test public void phoneJournalSurvivesReopenAndPreservesRawData() throws Exception {
        File database = new File(app.getCacheDir(), "bench-" + UUID.randomUUID() + ".db");
        PyObject ledger = app.mobile.callAttr("Ledger", database.getAbsolutePath());
        List<Integer> sent = new ArrayList<>();
        BoardSession link = new BoardSession(ledger, sent::add);
        start(link, ledger, sent, new StringBuilder(START).reverse().toString());
        ledger.callAttr("power", "start", 0L, 81, false);
        assertTrue(state(ledger).getBoolean("rotated"));
        assertEquals("ready",state(ledger).getString("phase"));
        String cells = apply(START, LINE[0]);
        link.accept(dump(new StringBuilder(cells).reverse().toString()));
        SystemClock.sleep(510);
        link.poll();
        assertEquals(1, state(ledger).getInt("plies"));
        ledger.callAttr("power", "sample", 300L, 79, false);
        link.end("Cable test.");
        ledger.callAttr("power", "lost", 314L, 78, false);
        ledger.callAttr("close");

        ledger = app.mobile.callAttr("Ledger", database.getAbsolutePath());
        assertTrue(state(ledger).getJSONArray("flags").toString().contains("Gap in sensor data"));
        JSONObject battery = state(ledger).getJSONObject("session");
        assertEquals("disconnected", battery.getString("state"));
        assertEquals(314, battery.getInt("seconds"));
        assertFalse(battery.getBoolean("external"));
        assertEquals(81, battery.getInt("start"));
        assertEquals(78, battery.getInt("last"));
        sent.clear();
        link = new BoardSession(ledger, sent::add);
        start(link, ledger, sent, new StringBuilder(cells).reverse().toString());
        for (int i=1; i<LINE.length; i++) {
            cells = apply(cells, LINE[i]);
            link.accept(dump(new StringBuilder(cells).reverse().toString()));
        }
        SystemClock.sleep(550);
        link.poll();
        link.end("");
        JSONObject game = call(ledger, "{\"op\":\"game\",\"id\":1}").getJSONObject("value");
        assertEquals("1-0", game.getString("result"));
        assertEquals(7, game.getJSONArray("moves").length());
        assertTrue(call(ledger, "{\"op\":\"pgn\",\"id\":1}").getString("value").contains("Qxf7#"));
        assertEquals(15, state(ledger).getJSONObject("counts").getInt("chunks"));
        File target = app.destination();
        String cursor = app.mobile.callAttr("snapshot", database.getAbsolutePath(),
                target.getAbsolutePath(), true).toString();
        assertEquals(game.getString("uid"), cursor);
        assertTrue(target.length() > 4096);
        ledger.callAttr("close");
    }

    private static void edits(BoardSession link, String... edits) throws IOException {
        for (String edit : edits) {
            link.accept(new byte[]{(byte) 0x8e, 0, 5, (byte) square(edit, 0),
                    (byte) ".PRNBKQprnbkq".indexOf(edit.charAt(2))});
        }
    }

    @Test public void staggeredResetPreservesTheScoreAndArmsTheNextGame() throws Exception {
        File db = new File(app.getCacheDir(), "bench-reset-" + UUID.randomUUID() + ".db");
        PyObject ledger = app.mobile.callAttr("Ledger", db.getAbsolutePath());
        List<Integer> sent = new ArrayList<>();
        BoardSession link = new BoardSession(ledger, sent::add);
        try {
            start(link, ledger, sent, START);
            String e4 = apply(START, "e2e4");
            for (int game = 1; game <= 2; game++) {
                edits(link, "e2.", "e3P", "e4P", "e3.");
                link.accept(dump(e4));
                SystemClock.sleep(510);
                link.poll();
                assertEquals(game, state(ledger).getInt("game_id"));
                edits(link, "e7.", "e5p");
                link.accept(dump(apply(e4, "e7e5")));
                SystemClock.sleep(510);
                link.poll();
                assertEquals(2, state(ledger).getInt("plies"));
                String[] white = {"e3P", "e4.", "e3.", "e2P"};
                String[] black = {"e5.", "e6p", "e6.", "e7p"};
                edits(link, game == 1 ? white : black);
                link.accept(dump(game == 1 ? apply(START, "e7e5") : e4));
                SystemClock.sleep(1_400);
                link.poll();
                JSONObject returning = state(ledger);
                assertTrue(returning.getBoolean("resetting"));
                assertTrue(returning.isNull("issue"));
                JSONObject live = new JSONObject(ledger.callAttr("live").toString());
                assertEquals("recording", live.getString("phase"));
                assertEquals("[\"e2e4\",\"e7e5\"]", live.getJSONArray("moves").toString());
                edits(link, game == 1 ? black : white);
                SystemClock.sleep(310);
                link.accept(dump(START));
                SystemClock.sleep(230);
                link.poll();
                JSONObject ready = state(ledger);
                assertEquals("ready", ready.getString("phase"));
                assertTrue(ready.getBoolean("last_reset"));
                assertEquals(game, ready.getJSONObject("counts").getInt("games"));
                assertEquals("ready", new JSONObject(ledger.callAttr("live").toString())
                        .getString("phase"));
                JSONObject saved = call(ledger, "{\"op\":\"game\",\"id\":" + game + "}")
                        .getJSONObject("value");
                assertEquals("pieces reset", saved.getString("termination"));
                assertEquals("*", saved.getString("result"));
                assertEquals(0, saved.getJSONArray("flags").length());
                assertEquals(live.getJSONArray("moves").toString(), saved.getJSONArray("moves").toString());
                assertEquals(saved.getString("uid"), ready.getString("closed"));
            }
        } finally {
            link.end("");
            ledger.callAttr("close");
        }
    }

    @Test public void suspendedPhoneQuarantinesQueuedMovesUntilRenewedHandshake() throws Exception {
        File database = new File(app.getCacheDir(), "bench-suspend-" + UUID.randomUUID() + ".db");
        PyObject ledger = app.mobile.callAttr("Ledger", database.getAbsolutePath());
        List<Integer> sent = new ArrayList<>();
        BoardSession link = new BoardSession(ledger, sent::add);
        try {
            start(link, ledger, sent, START);
            String first = apply(START, "e2e4");
            link.accept(dump(first));
            SystemClock.sleep(510);
            link.poll();
            assertEquals(1, state(ledger).getInt("plies"));

            // Simulate two seconds of deep sleep, below the ten-second stall threshold.
            // Only the private clock baselines change; accept() runs the real recovery.
            Field elapsed = BoardSession.class.getDeclaredField("previousElapsed");
            Field uptime = BoardSession.class.getDeclaredField("previousUptime");
            elapsed.setAccessible(true);
            uptime.setAccessible(true);
            elapsed.setLong(link, SystemClock.elapsedRealtime() - 2_000);
            uptime.setLong(link, SystemClock.uptimeMillis());
            sent.clear();
            byte[] queued = dump(apply(first, "e7e5"));
            assertEquals("Phone paused. Check the last move and wait for a full reading.",
                    link.accept(queued));
            assertEquals(Arrays.asList(0x4d), sent);
            link.accept(new byte[]{(byte)0x93,0,5,4,2});
            SystemClock.sleep(170);
            link.poll();
            SystemClock.sleep(690);
            // Even beyond startup quarantine, a queued legal reply before DUMP is untrusted.
            link.accept(queued);
            link.poll();
            JSONObject waiting = state(ledger);
            assertEquals(Arrays.asList(0x4d,0x44,0x42), sent);
            assertEquals("syncing", waiting.getString("phase"));
            assertFalse(waiting.getBoolean("confirmed_layout"));
            assertEquals("Queued e5 must never enter the score", 1, waiting.getInt("plies"));

            link.accept(dump(first));
            assertTrue(state(ledger).getBoolean("confirmed_layout"));
            link.accept(dump(apply(first, "c7c5")));
            SystemClock.sleep(510);
            link.poll();
            JSONObject resumed = state(ledger);
            assertEquals("recording", resumed.getString("phase"));
            assertEquals("[\"e4\",\"c5\"]", resumed.getJSONArray("line").toString());
            call(ledger, new JSONObject().put("op", "finish").put("result", "*")
                    .put("game_id", resumed.getInt("game_id"))
                    .put("revision", resumed.getInt("revision")).toString());
            JSONObject game = call(ledger, "{\"op\":\"game\",\"id\":1}").getJSONObject("value");
            assertTrue(game.getJSONArray("flags").toString().contains("Gap in sensor data"));
        } finally {
            link.end("");
            ledger.callAttr("close");
        }
    }

    private static PhoneClient fixture(int port) throws Exception {
        // Emulator-only in-memory QR image. The short-lived code never enters ADB or logs.
        Bitmap image;
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress("10.0.2.2", port), 8000);
            socket.setSoTimeout(5000);
            image = BitmapFactory.decodeStream(socket.getInputStream());
        }
        assertNotNull("Missing bench QR", image);
        int w = image.getWidth(), h = image.getHeight();
        int[] pixels = new int[w*h];
        image.getPixels(pixels, 0, w, 0, 0, w, h);
        BinaryBitmap qr = new BinaryBitmap(new HybridBinarizer(new RGBLuminanceSource(w,h,pixels)));
        PhoneClient peer = PhoneClient.parse(new QRCodeReader().decode(qr).getText());
        assertEquals("10.0.2.2", peer.host());
        return peer;
    }

    @Test public void findConnectedWifiWithoutUsingTheDefaultRoute() {
        ConnectivityManager cm = app.getSystemService(ConnectivityManager.class);
        Network primary = cm.getActiveNetwork();
        NetworkCapabilities cap = cm.getNetworkCapabilities(primary);
        assumeTrue(cap != null && cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                && !cap.hasTransport(NetworkCapabilities.TRANSPORT_VPN));
        // The callback must discover the connected Wi-Fi even without a usable
        // default. This uses the real ConnectivityService and leaves routes intact.
        assertEquals(primary, UploadJob.connectedWifi(cm, null));
        assertEquals(primary, UploadJob.connectedWifi(cm, primary));
        assertEquals(primary, cm.getActiveNetwork());
    }

    @Test public void preferTheWifiRouteWhenAnLteRouteIsSupplied() {
        ConnectivityManager cm = app.getSystemService(ConnectivityManager.class);
        Network cell = null, wifi = null;
        // The snapshot is only used to select the two emulator fixtures.
        for (Network n : cm.getAllNetworks()) {
            NetworkCapabilities cap = cm.getNetworkCapabilities(n);
            if (cap == null || cap.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
            if (cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) wifi = n;
            if (cap.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) cell = n;
        }
        assumeTrue(cell != null && wifi != null);
        assertEquals(wifi, UploadJob.connectedWifi(cm, cell));
    }

    private void awaitUpload(String busy) throws Exception {
        boolean simulateTap = "yes".equals(busy);
        boolean automatic = "auto".equals(busy);
        // Allow the one-minute capture retry plus scheduling and transfer time.
        long deadline = SystemClock.elapsedRealtime() + (automatic ? 90_000 : 45_000);
        while (SystemClock.elapsedRealtime() < deadline) {
            if (automatic) assertEquals("bench-live", app.selected);
            JSONObject s = UploadJob.status(app);
            if (!s.getBoolean("pending") && s.getLong("last") > 0) {
                assertTrue(s.getString("message"), s.getString("message").contains("new"));
                return;
            }
            if (simulateTap && !s.getBoolean("busy") && s.getString("message").contains("PC is busy")) {
                simulateTap = false;
                InstrumentationRegistry.getInstrumentation().runOnMainSync(() -> UploadJob.syncNow(app));
            }
            SystemClock.sleep(200);
        }
        fail(UploadJob.status(app).getString("message"));
    }

    private <T> T journal(Callable<T> action) throws Exception {
        FutureTask<T> task = new FutureTask<>(action);
        app.journal.post(task);
        return task.get(15, TimeUnit.SECONDS);
    }

    private static void liveControl(int port, String op, String phase, int plies) throws Exception {
        JSONObject command = new JSONObject().put("op", op);
        if (phase != null) command.put("phase", phase).put("plies", plies);
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress("10.0.2.2", port), 8000);
            socket.setSoTimeout(25_000);
            socket.getOutputStream().write((command + "\n").getBytes(StandardCharsets.UTF_8));
            socket.getOutputStream().flush();
            BufferedReader channel = new BufferedReader(new InputStreamReader(
                    socket.getInputStream(), StandardCharsets.UTF_8));
            String response = channel.readLine();
            assertNotNull("Desktop live fixture did not acknowledge " + op, response);
            assertTrue("Desktop live assertion failed", new JSONObject(response).getBoolean("ok"));
        }
    }

    private void refreshBoard(BoardSession session, String cells, long delay) throws Exception {
        // Keep the existing position fresh on USB while the live worker retries.
        SystemClock.sleep(delay);
        journal(() -> {
            assertEquals("", session.accept(dump(cells)));
            app.usbProgress = SystemClock.elapsedRealtime();
            app.publish();
            return null;
        });
    }

    private void stopSyntheticSession(BoardSession session, Runnable heartbeat) throws Exception {
        journal(() -> {
            app.journal.removeCallbacks(heartbeat);
            app.live.disconnected();
            if (session != null) session.end("");
            app.ledger.callAttr("power", "stop", app.sessionStarted == 0 ? 0L
                    : (SystemClock.elapsedRealtime() - app.sessionStarted) / 1000L, 80, false);
            app.selected = null;
            app.sessionStarted = app.usbProgress = 0L;
            app.publish();
            return null;
        });
    }

    @Test public void pairAndSyncOverVirtualWifi() throws Exception {
        String port = InstrumentationRegistry.getArguments().getString("qrport");
        String busy = InstrumentationRegistry.getArguments().getString("busy", "no");
        boolean automatic = "auto".equals(busy);
        assumeTrue(port != null);
        assertTrue(Build.HARDWARE.contains("ranchu") || Build.HARDWARE.contains("goldfish"));
        assertTrue("Grant local network permission on this emulator.", UploadJob.permitted(app));
        assertTrue(state(app.ledger).isNull("game_id"));
        String prior = UploadJob.status(app).getString("host");
        assertTrue(prior.isEmpty() || prior.equals("10.0.2.2"));
        JSONObject old = call(app.ledger, "{\"op\":\"games\"}");
        for (int i=0;i<old.getJSONArray("value").length();i++) {
            assertEquals("Android bench", old.getJSONArray("value").getJSONObject(i).getString("event"));
        }
        if (!prior.isEmpty()) assertTrue(UploadJob.forget(app));
        CountDownLatch paired = new CountDownLatch(1);
        AtomicReference<String> error = new AtomicReference<>();
        UploadJob.pair(app, fixture(Integer.parseInt(port)),
                message -> { error.set(message); paired.countDown(); });
        assertTrue(paired.await(35,TimeUnit.SECONDS));
        assertEquals("",error.get());
        final int controlPort = Integer.parseInt(port);
        AtomicReference<BoardSession> session = new AtomicReference<>();
        Runnable heartbeat = new Runnable() {
            @Override public void run() {
                if (!"bench-live".equals(app.selected)) return;
                // Model the real service tick: Wi-Fi remains outside the journal worker.
                app.usbProgress = SystemClock.elapsedRealtime();
                app.publish();
                app.journal.postDelayed(this, 400);
            }
        };
        try {
            if (old.getJSONArray("value").length() > 0) {
                // Pairing first imports the previous offline games, then a later game is queued.
                awaitUpload(automatic ? "no" : busy);
            }
            journal(() -> {
                PyObject ledger = app.ledger;
                call(ledger, "{\"op\":\"players\",\"white\":\"North\",\"black\":\"South\","
                        + "\"event\":\"Android bench\"}");
                List<Integer> sent = new ArrayList<>();
                BoardSession link = new BoardSession(ledger, sent::add);
                session.set(link);
                app.selected = "bench-live";
                app.sessionStarted = app.usbProgress = SystemClock.elapsedRealtime();
                ledger.callAttr("power", "start", 0L, 80, false);
                start(link,ledger,sent,START);
                app.live.connected();
                app.publish();
                app.journal.postDelayed(heartbeat, 400);
                return null;
            });
            liveControl(controlPort, "expect", "ready", 0);
            liveControl(controlPort, "outage", null, 0);
            String cells = START;
            for (int i = 0; i < LINE.length; i++) {
                if (automatic && i == 3) liveControl(controlPort, "outage", null, 0);
                if (automatic && i == LINE.length - 1) {
                    liveControl(controlPort, "arm-auto", null, 0);
                }
                cells = apply(cells, LINE[i]);
                final String reading = cells;
                journal(() -> {
                    session.get().accept(dump(reading));
                    SystemClock.sleep(540);
                    session.get().poll();
                    app.usbProgress = SystemClock.elapsedRealtime();
                    app.publish();
                    return null;
                });
                if (i == 0) {
                    liveControl(controlPort, "rejected", null, 0);
                    refreshBoard(session.get(), reading, 2_000);
                    liveControl(controlPort, "recover", "recording", 1);
                } else if (i == 1) {
                    liveControl(controlPort, "expect", "recording", 2);
                    // No new move or reconnect can rescue the next two failed
                    // heartbeats. Windows must receive this same score again.
                    for (int n = 0; n < 3; n++) refreshBoard(session.get(), reading, 3_000);
                    liveControl(controlPort, "idle", "recording", 2);
                    InstrumentationRegistry.getInstrumentation().runOnMainSync(
                            () -> UploadJob.setLive(app, false));
                    assertEquals("off", UploadJob.status(app).getString("liveState"));
                    liveControl(controlPort, "expect", "stopped", 0);
                } else if (i == 2) {
                    // The game continued while the viewer was disabled. Re-enabling
                    // needs the latest complete score without an archive or a new QR.
                    assertEquals(3, new JSONObject(app.state).getInt("plies"));
                    assertFalse(UploadJob.status(app).getBoolean("liveEnabled"));
                    liveControl(controlPort, "expect", "stopped", 0);
                    InstrumentationRegistry.getInstrumentation().runOnMainSync(
                            () -> UploadJob.setLive(app, true));
                    liveControl(controlPort, "expect", "recording", 3);
                } else if (automatic && i == 3) {
                    // Maintain a healthy USB stream until the receiver has been
                    // unavailable for longer than the PC's stale threshold.
                    for (int n = 0; n < 6; n++) refreshBoard(session.get(), reading, 3_000);
                    liveControl(controlPort, "resume-view", null, 0);
                } else {
                    liveControl(controlPort, "expect", i == LINE.length - 1 ? "saved" : "recording", i + 1);
                }
            }
            assertFalse(new JSONObject(app.state).getString("closed").isEmpty());
            if (automatic) {
                // Keep capture running until both sides confirm delivery, before any button press.
                awaitUpload(busy);
                liveControl(controlPort, "auto-receipt", null, 0);
            }
            stopSyntheticSession(session.get(), heartbeat);
            liveControl(controlPort, "expect", "stopped", 0);
            if (!automatic) awaitUpload(busy);
            // An explicit sync after the receipt must not send another copy.
            InstrumentationRegistry.getInstrumentation().runOnMainSync(() -> UploadJob.syncNow(app));
            app.files.submit(() -> {}).get(15, TimeUnit.SECONDS);
            JSONObject done = UploadJob.status(app);
            assertFalse(done.getBoolean("pending"));
            assertTrue(done.getString("message"), done.getString("message").contains("have been received"));
            liveControl(controlPort, "done", null, 0);
        } finally {
            try { stopSyntheticSession(session.get(), heartbeat); }
            finally { assertTrue(UploadJob.forget(app)); }
        }
    }
}
