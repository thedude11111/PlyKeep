package org.dgtledger.mobile;

import android.os.SystemClock;

import com.chaquo.python.PyObject;

import java.io.IOException;

/** Serialized on the journal thread. The watchdog also sees time spent in deep sleep. */
final class BoardSession {
    interface Writer { void write(int command) throws IOException; }

    private final PyObject ledger;
    private final Writer port;
    private long previousElapsed;
    private long previousUptime;
    private boolean open;
    private int retries;

    BoardSession(PyObject ledger, Writer port) {
        this.ledger = ledger;
        this.port = port;
    }

    private void send(int command) throws IOException {
        port.write(command);
        ledger.callAttr("sent", command);
    }

    void start() throws IOException {
        previousElapsed = SystemClock.elapsedRealtime();
        previousUptime = SystemClock.uptimeMillis();
        ledger.callAttr("connect");
        open = true;
        send(0x4d);
    }

    void end(String reason) {
        if (open) {
            open = false;
            ledger.callAttr("disconnect", reason);
        }
    }

    private String suspended() throws IOException {
        long elapsed = SystemClock.elapsedRealtime();
        long uptime = SystemClock.uptimeMillis();
        long interval = elapsed - previousElapsed;
        long asleep = interval - (uptime - previousUptime);
        previousElapsed = elapsed;
        previousUptime = uptime;
        if (asleep < 1_000 && interval < 10_000) return "";
        String gap = "Phone paused. Check the last move and wait for a full reading.";
        end(gap);
        start();
        return gap;
    }

    String accept(byte[] bytes) throws IOException {
        String gap = suspended();
        ledger.callAttr("receive", (Object) bytes);
        return gap;
    }

    String poll() throws IOException {
        String gap = suspended();
        int command = ledger.callAttr("step").toInt();
        if (command < 0) {
            if (++retries > 2) throw new IOException("No complete board reading. Check the USB cable.");
            gap = "No full board reading for 10 seconds. Checking USB again.";
            end(gap);
            start();
        } else if (command > 0) send(command);
        return gap;
    }

    void fresh() { retries = 0; }
}
