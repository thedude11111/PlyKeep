package org.dgtledger.mobile;

import org.json.JSONObject;
import org.junit.Test;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.cert.Certificate;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLHandshakeException;

import static org.junit.Assert.*;

/** Synthetic transport only: no socket, saved pairing or Android device is used. */
public class PhoneClientLiveGuardTest {
    private static PhoneClient client() {
        return PhoneClient.parse("dgt-ledger/1|192.168.12.34|8767|"
                + "0".repeat(64) + "|" + "a".repeat(64));
    }

    private static JSONObject snapshot() throws Exception {
        return new JSONObject().put("seq", 1).put("phase", "ready");
    }

    private static final class Connection extends HttpsURLConnection {
        final ByteArrayOutputStream sent = new ByteArrayOutputStream();
        Runnable onOutput = () -> { }, onStatus = () -> { }, onInput = () -> { };
        boolean disconnected;
        int status = 200;
        IOException outputFailure;

        Connection() throws Exception { super(new URL("https://192.168.12.34:8767/v1/live")); }
        @Override public void connect() { }
        @Override public void disconnect() { disconnected = true; }
        @Override public boolean usingProxy() { return false; }
        @Override public String getCipherSuite() { return "TLS_AES_128_GCM_SHA256"; }
        @Override public Certificate[] getLocalCertificates() { return null; }
        @Override public Certificate[] getServerCertificates() { return new Certificate[0]; }
        @Override public OutputStream getOutputStream() throws IOException {
            onOutput.run();
            if (outputFailure != null) throw outputFailure;
            return sent;
        }
        @Override public int getResponseCode() { onStatus.run(); return status; }
        @Override public InputStream getInputStream() {
            onInput.run();
            return new ByteArrayInputStream("{\"seq\":1}".getBytes(StandardCharsets.UTF_8));
        }
    }

    @Test public void supersededBeforeOpenDoesNotOpenTransport() throws Exception {
        PhoneClient.Open never = url -> { throw new AssertionError("Unexpected transport access."); };
        assertThrows(PhoneClient.Superseded.class, () -> client().live(never, snapshot(), () -> false));
    }

    @Test public void supersededDuringOpenDoesNotStartUpload() throws Exception {
        AtomicBoolean current = new AtomicBoolean(true);
        Connection connection = new Connection();
        connection.onOutput = () -> fail("Unexpected upload startup.");
        assertThrows(PhoneClient.Superseded.class, () -> client().live(url -> {
            current.set(false);
            return connection;
        }, snapshot(), current::get));
        assertTrue(connection.disconnected);
        assertEquals(0, connection.sent.size());
    }

    @Test public void supersededDuringOutputStartupWritesNoOldPosition() throws Exception {
        AtomicBoolean current = new AtomicBoolean(true);
        Connection connection = new Connection();
        connection.onOutput = () -> current.set(false);
        assertThrows(PhoneClient.Superseded.class,
                () -> client().live(url -> connection, snapshot(), current::get));
        assertTrue(connection.disconnected);
        assertEquals(0, connection.sent.size());
    }

    @Test public void supersededDuringReplyCannotAcknowledgeOldPosition() throws Exception {
        AtomicBoolean current = new AtomicBoolean(true);
        Connection connection = new Connection();
        connection.onInput = () -> current.set(false);
        assertThrows(PhoneClient.Superseded.class,
                () -> client().live(url -> connection, snapshot(), current::get));
        assertTrue(connection.disconnected);
        assertTrue(connection.sent.size() > 0);
    }

    @Test public void supersededTransportFailureKeepsItsDistinctOutcome() throws Exception {
        AtomicBoolean current = new AtomicBoolean(true);
        assertThrows(PhoneClient.Superseded.class, () -> client().live(url -> {
            current.set(false);
            throw new IOException("synthetic transport failure");
        }, snapshot(), current::get));
    }

    @Test public void receiverRefusalStillAppliesWhenPositionChanges() throws Exception {
        for (int status : new int[]{401, 403, 404, 409}) {
            AtomicBoolean current = new AtomicBoolean(true);
            Connection connection = new Connection();
            connection.status = status;
            connection.onStatus = () -> current.set(false);
            PhoneClient.Rejected refused = assertThrows(PhoneClient.Rejected.class,
                    () -> client().live(url -> connection, snapshot(), current::get));
            assertEquals(status, refused.status);
            assertTrue(connection.disconnected);
        }
    }

    @Test public void tlsRefusalStillAppliesWhenPositionChanges() throws Exception {
        AtomicBoolean current = new AtomicBoolean(true);
        Connection connection = new Connection();
        connection.onOutput = () -> current.set(false);
        connection.outputFailure = new SSLHandshakeException("synthetic TLS refusal");
        assertThrows(SSLException.class,
                () -> client().live(url -> connection, snapshot(), current::get));
        assertTrue(connection.disconnected);
        assertEquals(0, connection.sent.size());
    }

    @Test public void currentRequestAndExistingOverloadStillSucceed() throws Exception {
        Connection guarded = new Connection();
        client().live(url -> guarded, snapshot(), () -> true);
        assertTrue(guarded.sent.size() > 0);
        assertTrue(guarded.disconnected);
        Connection unguarded = new Connection();
        client().live(url -> unguarded, snapshot());
        assertArrayEquals(guarded.sent.toByteArray(), unguarded.sent.toByteArray());
        assertTrue(unguarded.disconnected);
    }
}
