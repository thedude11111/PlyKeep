package org.dgtledger.mobile;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpsConfigurator;
import com.sun.net.httpserver.HttpsServer;

import org.json.JSONObject;
import org.junit.After;
import org.junit.BeforeClass;
import org.junit.ClassRule;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.cert.Certificate;
import java.util.HexFormat;
import java.util.Random;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLHandshakeException;

import static org.junit.Assert.*;

public class PhoneClientTest {
    @ClassRule public static final TemporaryFolder certificates = new TemporaryFolder();
    @Rule public final TemporaryFolder files = new TemporaryFolder();

    private static final String ADDRESS = "192.168.12.34";
    private static final String CODE = "a".repeat(64);
    private static final String TOKEN = "8".repeat(64);
    private static final String GOOD = "{\"token\":\"" + TOKEN + "\"}";
    private static ServerIdentity valid;

    private HttpsServer server;
    private final AtomicInteger requests = new AtomicInteger();
    private volatile String target;
    private volatile String method;
    private volatile Headers headers;
    private volatile byte[] body;
    private volatile String reply = GOOD;
    private volatile int status = 200;
    private volatile boolean chunked;
    private final CountDownLatch received = new CountDownLatch(1);
    private final CountDownLatch resume = new CountDownLatch(1);
    private volatile boolean stall;

    private static String hash(byte[] bytes) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }

    // The test creates disposable, independent TLS identities. No checked-in test keys.
    private static final class ServerIdentity {
        final SSLContext tls;
        final String pin;

        ServerIdentity(String name, String date) throws Exception {
            File file = new File(certificates.newFolder(), "fixture.p12");
            String storePass = UUID.randomUUID().toString();
            String tool = File.separatorChar == '\\' ? "keytool.exe" : "keytool";
            ProcessBuilder pb = new ProcessBuilder(
                    new File(System.getProperty("java.home"), "bin/" + tool).getPath(),
                    "-genkeypair", "-keyalg", "EC", "-groupname", "secp256r1",
                    "-dname", "CN=dgt-ledger.local", "-ext", "SAN=dns:" + name,
                    "-ext", "eku=serverAuth", "-startdate", date, "-validity", "7",
                    "-storetype", "PKCS12", "-keystore", file.getPath(),
                    "-storepass:env", "DGT_FIXTURE_PASS", "-alias", "test", "-noprompt");
            pb.environment().put("DGT_FIXTURE_PASS", storePass);
            pb.redirectErrorStream(true);
            pb.redirectOutput(ProcessBuilder.Redirect.DISCARD);
            Process process = pb.start();
            assertTrue(process.waitFor(30, TimeUnit.SECONDS));
            assertEquals(0, process.exitValue());
            KeyStore store = KeyStore.getInstance("PKCS12");
            try (InputStream source = Files.newInputStream(file.toPath())) {
                store.load(source, storePass.toCharArray());
            }
            pin = hash(store.getCertificate("test").getEncoded());
            KeyManagerFactory key = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
            key.init(store, storePass.toCharArray());
            tls = SSLContext.getInstance("TLS");
            tls.init(key.getKeyManagers(), null, null);
        }
    }

    @BeforeClass public static void fixture() throws Exception {
        valid = new ServerIdentity("dgt-ledger.local", "-1d");
    }

    private void listen(ServerIdentity id) throws IOException {
        server = HttpsServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.setHttpsConfigurator(new HttpsConfigurator(id.tls));
        server.createContext("/", exchange -> {
            try {
                requests.incrementAndGet();
                headers = exchange.getRequestHeaders();
                method = exchange.getRequestMethod();
                target = exchange.getRequestURI().toString();
                body = exchange.getRequestBody().readAllBytes();
                received.countDown();
                if (stall) {
                    try {
                        resume.await(10, TimeUnit.SECONDS);
                    } catch (InterruptedException stop) {
                        Thread.currentThread().interrupt();
                    }
                }
                if (status == 307) exchange.getResponseHeaders().set("Location", "/unexpected");
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                byte[] bytes = reply.getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(status, chunked ? 0 : bytes.length);
                exchange.getResponseBody().write(bytes);
            } finally {
                exchange.close();
            }
        });
        server.start();
    }

    @After public void stopServer() {
        resume.countDown();
        if (server != null) server.stop(0);
    }

    // Reroute the test connection only. Production QR parsing must reject loopback.
    private HttpsURLConnection open(URL url) throws IOException {
        assertEquals("https", url.getProtocol());
        assertEquals(8767, url.getPort());
        assertEquals(ADDRESS, url.getHost());
        assertNull(url.getUserInfo());
        assertNull(url.getQuery());
        assertNull(url.getRef());
        URL local = new URL("https", "127.0.0.1", server.getAddress().getPort(), url.getPath());
        return (HttpsURLConnection) local.openConnection(Proxy.NO_PROXY);
    }

    private static String qr(String host, String pin, String token) {
        return "dgt-ledger/1|" + host + "|8767|" + pin + "|" + token;
    }

    private PhoneClient client() {
        return PhoneClient.parse(qr(ADDRESS, valid.pin, CODE));
    }

    /** Exercises the wire contract without opening any socket or using a saved pairing. */
    private static final class LiveConnection extends HttpsURLConnection {
        final ByteArrayOutputStream sent = new ByteArrayOutputStream();
        String reply = "{\"seq\":1}";
        int status = 200;
        long length = -1;
        boolean disconnected;
        boolean proxy;
        IOException outputFailure;
        InputStream input;
        final CountDownLatch closed = new CountDownLatch(1);

        LiveConnection(URL url) { super(url); }

        @Override public void connect() { }
        @Override public void disconnect() {
            disconnected = true;
            closed.countDown();
        }
        @Override public boolean usingProxy() { return proxy; }
        @Override public String getCipherSuite() { return "TLS_AES_128_GCM_SHA256"; }
        @Override public Certificate[] getLocalCertificates() { return null; }
        @Override public Certificate[] getServerCertificates() { return new Certificate[0]; }
        @Override public void setFixedLengthStreamingMode(long size) {
            super.setFixedLengthStreamingMode(size);
            length = size;
        }
        @Override public OutputStream getOutputStream() throws IOException {
            if (outputFailure != null) throw outputFailure;
            return sent;
        }
        @Override public int getResponseCode() { return status; }
        @Override public long getContentLengthLong() {
            return input == null ? reply.getBytes(StandardCharsets.UTF_8).length : -1;
        }
        @Override public InputStream getInputStream() {
            return input == null
                    ? new ByteArrayInputStream(reply.getBytes(StandardCharsets.UTF_8)) : input;
        }
    }

    private LiveConnection liveConnection() throws Exception {
        return new LiveConnection(new URL("https", ADDRESS, 8767, "/v1/live"));
    }

    @Test public void livePostsExactJsonWithPinnedTransportAndLongSequence() throws Exception {
        for (long sequence : new long[]{1, 4_294_967_297L, Long.MAX_VALUE}) {
            LiveConnection connection = liveConnection();
            connection.reply = "{\"seq\":" + sequence + "}";
            JSONObject snapshot = new JSONObject().put("seq", sequence).put("position", "\u265e");
            byte[] expected = snapshot.toString().getBytes(StandardCharsets.UTF_8);
            client().live(url -> {
                assertEquals(connection.getURL(), url);
                return connection;
            }, snapshot);
            assertEquals("POST", connection.getRequestMethod());
            assertEquals("application/json", connection.getRequestProperty("Content-Type"));
            assertEquals("Bearer " + CODE, connection.getRequestProperty("Authorization"));
            assertEquals("identity", connection.getRequestProperty("Accept-Encoding"));
            assertEquals("close", connection.getRequestProperty("Connection"));
            assertNull(connection.getRequestProperty("Expect"));
            assertNull(connection.getRequestProperty("X-SHA256"));
            assertEquals(expected.length, connection.length);
            assertArrayEquals(expected, connection.sent.toByteArray());
            assertEquals(3_000, connection.getConnectTimeout());
            assertEquals(3_000, connection.getReadTimeout());
            assertFalse(connection.getInstanceFollowRedirects());
            assertFalse(connection.getUseCaches());
            assertTrue(connection.getDoOutput());
            assertNotSame(HttpsURLConnection.getDefaultSSLSocketFactory(), connection.getSSLSocketFactory());
            assertNotSame(HttpsURLConnection.getDefaultHostnameVerifier(), connection.getHostnameVerifier());
            assertTrue(connection.disconnected);
        }
    }

    @Test public void liveSizeLimitCountsUtf8BytesBeforeConnecting() throws Exception {
        JSONObject snapshot = new JSONObject().put("seq", 1).put("text", "");
        int space = 24_576 - snapshot.toString().getBytes(StandardCharsets.UTF_8).length;
        String text = "\u00e9".repeat(space / 2) + "x".repeat(space % 2);
        snapshot.put("text", text);
        assertEquals(24_576, snapshot.toString().getBytes(StandardCharsets.UTF_8).length);
        LiveConnection connection = liveConnection();
        client().live(url -> connection, snapshot);
        assertEquals(24_576, connection.length);
        assertEquals(24_576, connection.sent.size());
        snapshot.put("text", text + "\u00e9");
        PhoneClient.Open never = url -> { throw new AssertionError("Unexpected network access."); };
        assertThrows(IOException.class, () -> client().live(never, snapshot));
    }

    @Test public void liveRejectsMissingOrNonPositiveIntegralSnapshotSequence() throws Exception {
        PhoneClient.Open never = url -> { throw new AssertionError("Unexpected network access."); };
        assertThrows(IOException.class, () -> client().live(never, null));
        for (String text : new String[]{"{}", "{\"seq\":0}", "{\"seq\":-1}",
                "{\"seq\":1.0}", "{\"seq\":\"1\"}", "{\"seq\":null}",
                "{\"seq\":9223372036854775808}"}) {
            JSONObject snapshot = new JSONObject(text);
            assertThrows(IOException.class, () -> client().live(never, snapshot));
        }
    }

    @Test public void liveRejectsInvalidOrMismatchedAcknowledgementsWithoutLeaking() throws Exception {
        JSONObject snapshot = new JSONObject().put("seq", 1);
        for (String text : new String[]{"{}", "{\"seq\":0}", "{\"seq\":-1}",
                "{\"seq\":2}", "{\"seq\":1.0}", "{\"seq\":\"1\"}",
                "{\"seq\":9223372036854775808}", "[]", "{\"seq\":1}{}",
                "{\"seq\":1}\0", TOKEN, " ".repeat(8193)}) {
            LiveConnection connection = liveConnection();
            connection.reply = text;
            IOException failure = assertThrows(IOException.class,
                    () -> client().live(url -> connection, snapshot));
            assertFalse(failure.toString().contains(TOKEN));
            assertNull(failure.getCause());
            assertTrue(connection.disconnected);
        }
    }

    @Test public void liveRejectsRedirectsProxyAndTlsFailuresWithoutLeaking() throws Exception {
        JSONObject snapshot = new JSONObject().put("seq", 1);
        for (int status : new int[]{307, 401, 409, 422, 503}) {
            LiveConnection connection = liveConnection();
            connection.status = status;
            connection.reply = TOKEN;
            PhoneClient.Rejected failure = assertThrows(PhoneClient.Rejected.class,
                    () -> client().live(url -> connection, snapshot));
            assertEquals(status, failure.status);
            assertFalse(failure.toString().contains(TOKEN));
            assertTrue(connection.disconnected);
        }
        LiveConnection proxy = liveConnection();
        proxy.proxy = true;
        assertThrows(IOException.class, () -> client().live(url -> proxy, snapshot));
        assertEquals(0, proxy.sent.size());
        assertTrue(proxy.disconnected);
        LiveConnection tls = liveConnection();
        tls.outputFailure = new SSLHandshakeException(TOKEN);
        SSLException failure = assertThrows(SSLException.class,
                () -> client().live(url -> tls, snapshot));
        assertFalse(failure.toString().contains(TOKEN));
        assertNull(failure.getCause());
        assertTrue(tls.disconnected);
    }

    @Test(timeout = 8_000) public void liveDeadlineCancelsStalledResponse() throws Exception {
        LiveConnection connection = liveConnection();
        connection.input = new InputStream() {
            @Override public int read() throws IOException {
                try {
                    if (!connection.closed.await(7, TimeUnit.SECONDS)) {
                        throw new AssertionError("Live deadline did not disconnect.");
                    }
                    throw new IOException(TOKEN);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new InterruptedIOException();
                }
            }
        };
        PhoneClient waiting = client();
        assertThrows(InterruptedIOException.class,
                () -> waiting.live(url -> connection, new JSONObject().put("seq", 1)));
        assertTrue(connection.disconnected);
        PhoneClient.Open never = url -> { throw new AssertionError("Unexpected network access."); };
        assertThrows(InterruptedIOException.class,
                () -> waiting.live(never, new JSONObject().put("seq", 2)));
    }

    @Test public void strictPrivateCodesOnly() {
        for (String host : new String[]{"10.1.2.3", "172.16.0.1", "172.31.250.9", ADDRESS}) {
            String text = qr(host, valid.pin, CODE);
            PhoneClient parsed = PhoneClient.parse(text);
            assertEquals(host, parsed.host());
            assertTrue(text.equals(parsed.encode()));
            assertFalse(parsed.toString().contains(CODE));
        }
        for (String host : new String[]{"127.0.0.1", "localhost", "172.15.0.1", "172.32.1.2",
                "192.169.1.1", "192.168.1.256", "::1", "192.168.1.1/xx", "192.168.1.1@evil",
                "10.0.0.1 ", "010.0.0.1", "10.0x0.0.0", "10.0.00.1", "10.0.1", "167772161",
                "10.0.0.2.", "10.0.0.+2", "10.0.0.١", "10.0.0.2:8767", "10.0.0.1?x"}) {
            assertThrows(IllegalArgumentException.class, () -> PhoneClient.parse(qr(host, valid.pin, CODE)));
        }
        String text = qr(ADDRESS, valid.pin, CODE);
        for (String invalid : new String[]{null, text + "\n", text.substring(1), text + "|",
                text.replace("|8767|", "|80|"), text.substring(0, text.length() - 1),
                text.replace(CODE, CODE.toUpperCase()), text.replace(valid.pin, "g".repeat(64))}) {
            IllegalArgumentException failure =
                    assertThrows(IllegalArgumentException.class, () -> PhoneClient.parse(invalid));
            assertFalse(failure.getMessage().contains(CODE));
        }
    }

    @Test public void pairThenStreamExactBytesWithNewCredential() throws Exception {
        listen(valid);
        PhoneClient paired = client().pair(this::open);
        assertEquals(1, requests.get());
        assertEquals("POST", method);
        assertEquals("/v1/pair", target);
        assertTrue(("Bearer " + CODE).equals(headers.getFirst("Authorization")));
        assertEquals("0", headers.getFirst("Content-Length"));
        assertEquals(0, body.length);
        assertTrue(paired.encode().equals(qr(ADDRESS, valid.pin, TOKEN)));

        byte[] bytes = new byte[201_007];
        new Random(1985).nextBytes(bytes);
        File data = files.newFile();
        Files.write(data.toPath(), bytes);
        reply = "{\"sha256\":\"" + hash(bytes) + "\",\"imported\":2,\"skipped\":1,"
                + "\"conflicts\":1,\"active\":0,\"secret\":\"ignored\"}";
        chunked = true;
        JSONObject receipt = PhoneClient.parse(paired.encode()).send(this::open, data);
        assertEquals(2, requests.get());
        assertEquals("POST", method);
        assertEquals("/v1/archive", target);
        assertTrue(("Bearer " + TOKEN).equals(headers.getFirst("Authorization")));
        assertEquals("application/octet-stream", headers.getFirst("Content-Type"));
        assertEquals("100-continue", headers.getFirst("Expect"));
        assertEquals("identity", headers.getFirst("Accept-Encoding"));
        assertEquals(String.valueOf(bytes.length), headers.getFirst("Content-Length"));
        assertNull(headers.getFirst("Transfer-Encoding"));
        assertEquals(hash(bytes), headers.getFirst("X-SHA256"));
        assertArrayEquals(bytes, body);
        assertEquals(2, receipt.getInt("imported"));
        assertEquals(1, receipt.getInt("conflicts"));
        assertEquals(5, receipt.length());
    }

    @Test public void wrongCertificateSendsNoHeadersOrGame() throws Exception {
        listen(valid);
        PhoneClient other = PhoneClient.parse(qr(ADDRESS, "0".repeat(64), CODE));
        File data = files.newFile();
        Files.write(data.toPath(), new byte[1024]);
        assertThrows(SSLException.class, () -> other.pair(this::open));
        assertThrows(SSLException.class, () -> other.send(this::open, data));
        assertEquals(0, requests.get());
    }

    @Test public void rejectWrongDnsIdentityEvenIfPinned() throws Exception {
        ServerIdentity other = new ServerIdentity("example.invalid", "-1d");
        listen(other);
        PhoneClient pinned = PhoneClient.parse(qr(ADDRESS, other.pin, CODE));
        assertThrows(SSLException.class, () -> pinned.pair(this::open));
        assertEquals(0, requests.get());
    }

    @Test public void rejectExpiredLeafEvenIfPinned() throws Exception {
        ServerIdentity old = new ServerIdentity("dgt-ledger.local", "-15d");
        listen(old);
        PhoneClient pinned = PhoneClient.parse(qr(ADDRESS, old.pin, CODE));
        assertThrows(SSLException.class, () -> pinned.pair(this::open));
        assertEquals(0, requests.get());
    }

    @Test public void rejectRedirectsAndPropagateStatusOnly() throws Exception {
        listen(valid);
        for (int code : new int[]{307, 401, 409, 422, 503}) {
            status = code;
            reply = TOKEN;
            PhoneClient.Rejected failure =
                    assertThrows(PhoneClient.Rejected.class, () -> client().pair(this::open));
            assertEquals(code, failure.status);
            assertFalse(failure.getMessage().contains(TOKEN));
        }
        assertEquals(5, requests.get());
    }

    @Test public void rejectInvalidAndOverlongRepliesWithoutLeakingSecrets() throws Exception {
        listen(valid);
        for (String invalid : new String[]{GOOD.replace(TOKEN, CODE), GOOD.replace(TOKEN, "abc"),
                GOOD + "{}", GOOD + "\0", "{\"token\":1}", "[1]", TOKEN, GOOD + " ".repeat(8192)}) {
            reply = invalid;
            IOException failure = assertThrows(IOException.class, () -> client().pair(this::open));
            assertFalse(failure.toString().contains(TOKEN));
            assertNull(failure.getCause());
        }
        chunked = true;
        assertThrows(IOException.class, () -> client().pair(this::open));
    }

    @Test public void rejectStaleOrImpossibleReceipts() throws Exception {
        listen(valid);
        File data = files.newFile();
        byte[] bytes = new byte[512];
        Files.write(data.toPath(), bytes);
        String correct = hash(bytes);
        String receipt = "{\"sha256\":\"" + correct + "\",\"imported\":1,\"skipped\":2,"
                + "\"conflicts\":0,\"active\":0}";
        for (String bad : new String[]{receipt.replace(correct, TOKEN),
                receipt.replace(":1,", ":-1,"), receipt.replace(":2,", ":\"2\","),
                receipt.replace(":2,", ":10000,"), receipt.replace(":0}", ":2}"),
                receipt.replace("\"active\"", "\"other\""), receipt.replace(":1,", ":1.0,")}) {
            reply = bad;
            assertThrows(IOException.class, () -> client().send(this::open, data));
        }
        reply = receipt.replace(":2,", ":9999,");
        assertEquals(9999, client().send(this::open, data).getInt("skipped"));
    }

    @Test public void cancellationAndShortFilesDoNotConnect() throws Exception {
        PhoneClient noUpload = client();
        PhoneClient.Open never = url -> { throw new AssertionError("Unexpected network access."); };
        File small = files.newFile();
        assertThrows(IOException.class, () -> noUpload.send(never, small));
        noUpload.cancel();
        assertThrows(InterruptedIOException.class, () -> noUpload.pair(never));
    }

    @Test(timeout = 15_000) public void cancellationAbortsAStalledResponse() throws Exception {
        listen(valid);
        stall = true;
        PhoneClient waiting = client();
        var worker = Executors.newSingleThreadExecutor();
        try {
            var upload = worker.submit(() -> assertThrows(IOException.class,
                    () -> waiting.pair(this::open)));
            assertTrue(received.await(5, TimeUnit.SECONDS));
            waiting.cancel();
            upload.get(3, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
            worker.shutdownNow();
        }
    }
}
