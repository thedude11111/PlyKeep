package org.dgtledger.mobile;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

public class ManualExportTest {
    @Test public void changedSnapshotCannotPassAsACompleteArchive() throws IOException {
        byte[] archive = new byte[131072];
        archive[archive.length - 1] = 42;
        for (int declared : new int[]{archive.length - 4096, archive.length + 4096}) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            assertThrows(IOException.class, () -> ManualExport.write(
                    new ByteArrayInputStream(archive), declared, out, out::size));
        }
        ByteArrayOutputStream retry = new ByteArrayOutputStream();
        assertTrue(ManualExport.write(new ByteArrayInputStream(archive), archive.length, retry, retry::size));
        assertArrayEquals(archive, retry.toByteArray());
    }

    @Test public void rejectsShortFilesAndStaleTrailingBytes() {
        byte[] pgn = "1. e4 e5 *".getBytes(StandardCharsets.UTF_8);
        for (int actual : new int[]{0, pgn.length - 1, pgn.length + 1}) {
            assertThrows(IOException.class, () -> ManualExport.write(
                    new ByteArrayInputStream(pgn), pgn.length, new ByteArrayOutputStream(), () -> actual));
        }
    }

    @Test public void lateStorageFailurePreventsSuccessAndAWriteOnlyRetryStillWorks() throws IOException {
        byte[] pgn = "[Event \"Café\"]\n\n1. e4 *".getBytes(StandardCharsets.UTF_8);
        ByteArrayOutputStream full = new ByteArrayOutputStream() {
            @Override public void close() throws IOException { throw new IOException("Disk full"); }
        };
        assertThrows(IOException.class, () -> ManualExport.write(
                new ByteArrayInputStream(pgn), pgn.length, full, full::size));

        ByteArrayOutputStream pipe = new ByteArrayOutputStream();
        assertFalse(ManualExport.write(new ByteArrayInputStream(pgn), pgn.length, pipe, () -> -1));
        assertArrayEquals(pgn, pipe.toByteArray());
    }
}
