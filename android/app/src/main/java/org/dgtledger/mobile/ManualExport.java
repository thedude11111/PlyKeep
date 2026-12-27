package org.dgtledger.mobile;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.function.LongSupplier;

/** Copy a fixed snapshot and close the document before reporting success. */
final class ManualExport {
    static boolean write(InputStream input, long size, OutputStream output, LongSupplier savedSize)
            throws IOException {
        try (output) {
            byte[] buffer = new byte[65536];
            long remaining = size;
            while (remaining > 0) {
                int n = input.read(buffer, 0, (int) Math.min(remaining, buffer.length));
                if (n <= 0) throw new IOException("Export source shortened.");
                output.write(buffer, 0, n);
                remaining -= n;
            }
            if (input.read() != -1) throw new IOException("Export source grew.");
            output.flush();
            // Pipes can accept output without exposing a size or granting read access.
            long actual = savedSize.getAsLong();
            if (actual < 0) return false;
            if (actual != size) throw new IOException("Incorrect document length.");
            return true;
        }
    }
}
