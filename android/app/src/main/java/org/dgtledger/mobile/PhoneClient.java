package org.dgtledger.mobile;

import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.net.HttpRetryException;
import java.net.ProtocolException;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Collection;
import java.util.List;
import java.util.Timer;
import java.util.TimerTask;
import java.util.function.BooleanSupplier;
import java.util.regex.Pattern;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** Send-only channel to a specific desktop. Each job has its own cancellable client. */
final class PhoneClient {
    /** The caller supplies a Wi-Fi Network.openConnection(url, Proxy.NO_PROXY). */
    interface Open {
        HttpsURLConnection open(URL url) throws IOException;
    }

    static final class Rejected extends IOException {
        private static final long serialVersionUID = 1L;
        final int status;

        Rejected(int status) {
            super("The receiver replied with HTTP " + status + ".");
            this.status = status;
        }
    }

    /** The ephemeral snapshot was replaced or expired before delivery completed. */
    static final class Superseded extends InterruptedIOException {
        private static final long serialVersionUID = 1L;

        Superseded() { super("Live snapshot superseded."); }
    }

    private static final String PREFIX = "dgt-ledger/1";
    private static final String SERVER_NAME = "dgt-ledger.local";
    private static final Pattern HEX = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern OCTET = Pattern.compile("0|[1-9][0-9]{0,2}");
    private static final long MAX_BYTES = 2L * 1024 * 1024 * 1024;
    private static final int MAX_RESPONSE = 8192;
    private static final int MAX_LIVE_BYTES = 24_576;
    private final String host;
    private final String pin;
    private final String token;
    private volatile HttpsURLConnection active;
    private volatile boolean cancelled;

    private PhoneClient(String host, String pin, String token) {
        this.host = host;
        this.pin = pin;
        this.token = token;
    }

    static PhoneClient parse(String code) {
        if (code != null && code.length() <= 170) {
            String[] parts = code.split("\\|", -1);
            if (parts.length == 5 && PREFIX.equals(parts[0]) && privateAddress(parts[1])
                    && "8767".equals(parts[2]) && HEX.matcher(parts[3]).matches()
                    && HEX.matcher(parts[4]).matches()) {
                return new PhoneClient(parts[1], parts[3], parts[4]);
            }
        }
        throw new IllegalArgumentException("Use a PlyKeep pairing code from a private network.");
    }

    private static boolean privateAddress(String host) {
        String[] octets = host.split("\\.", -1);
        if (octets.length != 4) return false;
        for (String value : octets) {
            if (!OCTET.matcher(value).matches() || Integer.parseInt(value) > 255) return false;
        }
        int first = Integer.parseInt(octets[0]);
        int second = Integer.parseInt(octets[1]);
        return first == 10 || first == 172 && second >= 16 && second <= 31
                || first == 192 && second == 168;
    }

    String host() {
        return host;
    }

    /** Sensitive. Store only in private app storage, never logs or UI state. */
    String encode() {
        return PREFIX + "|" + host + "|8767|" + pin + "|" + token;
    }

    PhoneClient pair(Open open) throws IOException {
        Object issued = post(open, null).opt("token");
        if (!(issued instanceof String) || !HEX.matcher((String) issued).matches()
                || token.equals(issued)) {
            throw new IOException("The receiver did not issue a new pairing.");
        }
        return new PhoneClient(host, pin, (String) issued);
    }

    JSONObject send(Open open, File data) throws IOException {
        if (data == null || !data.isFile()) throw new IOException("Snapshot unavailable.");
        return post(open, data);
    }

    void live(Open open, JSONObject snapshot) throws IOException {
        live(open, snapshot, () -> true);
    }

    void live(Open open, JSONObject snapshot, BooleanSupplier current) throws IOException {
        if (snapshot == null) throw new IOException("Snapshot unavailable.");
        post(open, null, snapshot, current);
    }

    /** Cancellation also covers hashing and connection startup. Recreate for another job. */
    void cancel() {
        cancelled = true;
        HttpsURLConnection connection = active;
        if (connection != null) connection.disconnect();
    }

    private void checkRunning() throws InterruptedIOException {
        if (cancelled || Thread.currentThread().isInterrupted()) {
            throw new InterruptedIOException("Transfer cancelled.");
        }
    }

    private void checkRunning(BooleanSupplier current) throws InterruptedIOException {
        if (!current.getAsBoolean()) throw new Superseded();
        checkRunning();
    }

    private JSONObject post(Open open, File data) throws IOException {
        return post(open, data, null, () -> true);
    }

    private synchronized JSONObject post(Open open, File data, JSONObject snapshot,
                                         BooleanSupplier current) throws IOException {
        checkRunning(current);
        boolean live = snapshot != null;
        boolean pairing = data == null && !live;
        Timer timer = new Timer("ledger-transfer-deadline", true);
        timer.schedule(new TimerTask() {
            @Override public void run() { PhoneClient.this.cancel(); }
        }, live ? 5_000L : pairing ? 30_000L : 1_200_000L);
        try (FileInputStream file = data == null ? null : new FileInputStream(data)) {
            long sequence = live ? sequence(snapshot) : 0;
            String json = live ? snapshot.toString() : null;
            if (live && json == null) throw new IOException("Invalid live snapshot.");
            byte[] payload = live ? json.getBytes(StandardCharsets.UTF_8) : null;
            long size = live ? payload.length : pairing ? 0 : file.getChannel().size();
            if (live ? size > MAX_LIVE_BYTES : !pairing && (size < 512 || size > MAX_BYTES)) {
                throw new IOException("Invalid snapshot size.");
            }
            String digest = live || pairing ? null : digest(file, size);
            checkRunning(current);
            URL url = new URL("https", host, 8767,
                    live ? "/v1/live" : pairing ? "/v1/pair" : "/v1/archive");
            HttpsURLConnection connection = open.open(url);
            active = connection;
            checkRunning(current);
            if (connection.usingProxy()) throw new IOException("A direct connection is required.");
            authenticate(connection);
            connection.setConnectTimeout(live ? 3_000 : 8_000);
            connection.setReadTimeout(live ? 3_000 : pairing ? 15_000 : 90_000);
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(size);
            connection.setRequestProperty("Connection", "close");
            connection.setRequestProperty("Accept-Encoding", "identity");
            connection.setRequestProperty("Authorization", "Bearer " + token);
            connection.setRequestProperty("Content-Type",
                    live ? "application/json" : "application/octet-stream");
            if (!live && !pairing) {
                connection.setRequestProperty("X-SHA256", digest);
                // Let a busy receiver refuse a large upload before its body is sent.
                connection.setRequestProperty("Expect", "100-continue");
            }
            checkRunning(current);
            try (OutputStream output = beginUpload(connection)) {
                // Connection/TLS startup may have crossed a reconnect or phone sleep.
                checkRunning(current);
                if (live) output.write(payload);
                else if (!pairing) stream(file, size, null, output);
            }
            checkRunning(current);
            int status = connection.getResponseCode();
            if (status < 100) throw new IOException("Invalid HTTP response.");
            if (status != 200) throw new Rejected(status);
            JSONObject reply = response(connection, current);
            checkRunning(current);
            if (live) {
                if (sequence(reply) != sequence) throw new IOException("Incorrect sequence.");
                return reply;
            }
            if (pairing) return reply;
            if (!digest.equals(reply.opt("sha256"))) throw new IOException("Incorrect checksum.");
            JSONObject receipt = new JSONObject().put("sha256", digest);
            int total = 0;
            for (String key : new String[]{"imported", "skipped", "conflicts", "active"}) {
                Object count = reply.opt(key);
                if (!(count instanceof Integer) || (int) count < 0
                        || (int) count > ("active".equals(key) ? 1 : 10_000)) {
                    throw new IOException("Invalid receipt count.");
                }
                total += (int) count;
                receipt.put(key, count);
            }
            if (total > 10_000) throw new IOException("Invalid receipt total.");
            return receipt;
        } catch (Rejected e) {
            throw e;
        } catch (Superseded e) {
            throw e;
        } catch (HttpRetryException e) {
            throw new Rejected(e.responseCode());
        } catch (SSLHandshakeException | SSLPeerUnverifiedException | GeneralSecurityException e) {
            checkRunning();
            throw new SSLException("Could not verify this desktop. Check pairing and device time.");
        } catch (IOException | JSONException | SecurityException e) {
            checkRunning(current);
            // Provider and parser exceptions can include private paths or response text.
            throw new IOException("Transfer incomplete. Check the receiver and Wi-Fi.");
        } finally {
            timer.cancel();
            HttpsURLConnection connection = active;
            active = null;
            if (connection != null) connection.disconnect();
        }
    }

    private static long sequence(JSONObject snapshot) throws IOException {
        Object value = snapshot.opt("seq");
        if (!(value instanceof Integer) && !(value instanceof Long)) {
            throw new IOException("Invalid sequence.");
        }
        long sequence = ((Number) value).longValue();
        if (sequence <= 0) throw new IOException("Invalid sequence.");
        return sequence;
    }

    private static OutputStream beginUpload(HttpsURLConnection connection) throws IOException {
        try {
            return connection.getOutputStream();
        } catch (ProtocolException failure) {
            // Some implementations signal a final response to Expect here.
            int status = connection.getResponseCode();
            if (status >= 300 && status < 600) throw new Rejected(status);
            throw failure;
        }
    }

    private String digest(FileInputStream input, long size) throws IOException, GeneralSecurityException {
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        stream(input, size, hash, null);
        input.getChannel().position(0);
        return hex(hash.digest());
    }

    private void stream(InputStream input, long size, MessageDigest hash, OutputStream output)
            throws IOException {
        byte[] buffer = new byte[65536];
        long remaining = size;
        while (remaining > 0) {
            checkRunning();
            int n = input.read(buffer, 0, (int) Math.min(remaining, buffer.length));
            if (n <= 0) throw new IOException("Snapshot shortened.");
            if (hash != null) hash.update(buffer, 0, n);
            else output.write(buffer, 0, n);
            remaining -= n;
        }
        if (input.read() != -1) throw new IOException("Snapshot changed.");
    }

    private JSONObject response(HttpsURLConnection connection, BooleanSupplier current)
            throws IOException, JSONException {
        long declared = connection.getContentLengthLong();
        if (declared > MAX_RESPONSE) throw new IOException("Large reply.");
        byte[] buffer = new byte[MAX_RESPONSE + 1];
        int size = 0;
        try (InputStream input = connection.getInputStream()) {
            while (size < buffer.length) {
                checkRunning(current);
                int count = input.read(buffer, size, buffer.length - size);
                if (count == -1) break;
                size += count;
            }
        }
        if (size > MAX_RESPONSE || size == 0 || declared >= 0 && declared != size) {
            throw new IOException("Invalid reply size.");
        }
        String text = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(buffer, 0, size)).toString();
        JSONTokener reader = new JSONTokener(text);
        Object value = reader.nextValue();
        if (!(value instanceof JSONObject) || text.indexOf('\0') >= 0 || reader.nextClean() != 0) {
            throw new IOException("Invalid response.");
        }
        return (JSONObject) value;
    }

    private static String hex(byte[] digest) {
        String chars = "0123456789abcdef";
        StringBuilder result = new StringBuilder(digest.length * 2);
        for (byte b : digest) result.append(chars.charAt((b & 255) >>> 4)).append(chars.charAt(b & 15));
        return result.toString();
    }

    // The private IP is a route. The identity is the exact certificate from the desktop QR.
    // Check it in the TLS handshake, before HttpsURLConnection can write even a header.
    private void authenticate(HttpsURLConnection connection) throws GeneralSecurityException {
        SSLContext context = SSLContext.getInstance("TLS");
        X509TrustManager trust = new X509TrustManager() {
            @Override public void checkServerTrusted(X509Certificate[] chain, String type)
                    throws CertificateException {
                if (chain == null || chain.length == 0) throw new CertificateException();
                verifyLeaf(chain[0]);
            }

            @Override public void checkClientTrusted(X509Certificate[] chain, String type)
                    throws CertificateException {
                throw new CertificateException();
            }

            @Override public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        };
        context.init(null, new TrustManager[]{trust}, null);
        connection.setSSLSocketFactory(context.getSocketFactory());
        connection.setHostnameVerifier((name, session) -> {
            try {
                verifyLeaf((X509Certificate) session.getPeerCertificates()[0]);
                return "TLSv1.2".equals(session.getProtocol()) || "TLSv1.3".equals(session.getProtocol());
            } catch (CertificateException | SSLException | RuntimeException e) {
                return false;
            }
        });
    }

    private void verifyLeaf(X509Certificate leaf) throws CertificateException {
        leaf.checkValidity();
        try {
            String fingerprint = hex(MessageDigest.getInstance("SHA-256").digest(leaf.getEncoded()));
            if (!pin.equals(fingerprint)) throw new CertificateException();
        } catch (GeneralSecurityException e) {
            throw new CertificateException("The receiver certificate does not match the pairing.");
        }
        Collection<List<?>> names = leaf.getSubjectAlternativeNames();
        if (names != null) {
            for (List<?> entry : names) {
                if (entry.size() == 2 && Integer.valueOf(2).equals(entry.get(0))
                        && SERVER_NAME.equals(entry.get(1))) return;
            }
        }
        throw new CertificateException("Missing PlyKeep receiver identity.");
    }
}
