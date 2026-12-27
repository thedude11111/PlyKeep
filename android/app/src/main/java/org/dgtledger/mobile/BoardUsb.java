package org.dgtledger.mobile;

import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.os.Process;

import com.hoho.android.usbserial.driver.CdcAcmSerialDriver;
import com.hoho.android.usbserial.driver.FtdiSerialDriver;
import com.hoho.android.usbserial.driver.UsbId;
import com.hoho.android.usbserial.driver.UsbSerialDriver;
import com.hoho.android.usbserial.driver.UsbSerialPort;
import com.hoho.android.usbserial.util.SerialInputOutputManager;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.Consumer;

/** One user-selected USB attachment. Only the recorder decides what bytes to send. */
final class BoardUsb implements AutoCloseable {
    private static final Map<String, String> attachments = new HashMap<>();

    private final UsbSerialPort port;
    private final SerialInputOutputManager io;
    private volatile boolean closed;

    // Descriptor inspection only. Generic FTDI adapters and CDC devices can serve
    // unrelated instruments. Neither a vendor ID nor the attach intent proves DGT.
    private static UsbSerialDriver driver(UsbDevice device) {
        if (device.getVendorId() == UsbId.VENDOR_FTDI
                && (device.getProductId() == UsbId.FTDI_FT232R
                    || device.getProductId() == UsbId.FTDI_FT231X)
                && device.getInterfaceCount() == 1) {
            UsbInterface usb = device.getInterface(0);
            // The FTDI driver takes endpoints 0 and 1 in that order.
            if (usb.getEndpointCount() >= 2 && bulk(usb.getEndpoint(0), UsbConstants.USB_DIR_IN)
                    && bulk(usb.getEndpoint(1), UsbConstants.USB_DIR_OUT)) {
                return new FtdiSerialDriver(device);
            }
        }
        if (CdcAcmSerialDriver.probe(device)) {
            UsbSerialDriver cdc = new CdcAcmSerialDriver(device);
            if (cdc.getPorts().size() == 1) return cdc;
        }
        return null;
    }

    private static boolean bulk(UsbEndpoint endpoint, int direction) {
        return endpoint.getType() == UsbConstants.USB_ENDPOINT_XFER_BULK
                && endpoint.getDirection() == direction;
    }

    static synchronized List<UsbDevice> devices(UsbManager manager) {
        List<UsbDevice> devices = new ArrayList<>();
        Set<String> present = new HashSet<>();
        if (manager != null) {
            for (UsbDevice device : manager.getDeviceList().values()) {
                if (driver(device) == null) continue;
                present.add(key(device));
                devices.add(device);
            }
        }
        attachments.keySet().retainAll(present);
        devices.sort(Comparator.comparing(UsbDevice::getDeviceName));
        return devices;
    }

    // Help distinguish "no data connection" from "unsupported USB layout".
    // No permission, transfers, serial numbers or device-provided text are needed.
    static List<String> unsupported(UsbManager manager) {
        List<String> details = new ArrayList<>();
        if (manager != null) for (UsbDevice device : manager.getDeviceList().values()) {
            if (driver(device) != null) continue;
            StringBuilder line = new StringBuilder(String.format(Locale.ROOT,
                    "%04X:%04X", device.getVendorId(), device.getProductId()));
            for (int i = 0; i < device.getInterfaceCount() && i < 6; i++) {
                UsbInterface inf = device.getInterface(i);
                line.append(String.format(Locale.ROOT, " · %02X/%02X/%02X", inf.getInterfaceClass(),
                        inf.getInterfaceSubclass(), inf.getInterfaceProtocol()));
            }
            details.add(line.toString());
            if (details.size() == 8) break;
        }
        return details;
    }

    static String label(UsbDevice device) {
        UsbSerialDriver match = driver(device);
        String type = match instanceof FtdiSerialDriver ? "FTDI"
                : match instanceof CdcAcmSerialDriver ? "CDC ACM" : "USB";
        return String.format(Locale.ROOT, "%s · %04X:%04X · USB %d", type,
                device.getVendorId(), device.getProductId(), device.getDeviceId());
    }

    // Android's USB path can be recycled. Forget the token on observed detach.
    // No serial numbers or persistent identifiers are required.
    private static String key(UsbDevice device) {
        return device.getDeviceName() + "/" + device.getVendorId() + "/" + device.getProductId()
                + "/" + device.getInterfaceCount();
    }

    static synchronized String identity(UsbDevice device) {
        return attachments.computeIfAbsent(key(device), ignored -> UUID.randomUUID().toString());
    }

    static synchronized void detached(UsbDevice device) {
        attachments.remove(key(device));
    }

    static synchronized UsbDevice resolve(UsbManager manager, String identity) {
        if (identity == null) return null;
        for (UsbDevice device : devices(manager)) {
            if (identity.equals(identity(device))) return device;
        }
        return null;
    }

    private static UsbDevice selected(UsbManager manager, String identity) throws IOException {
        if (Thread.currentThread().isInterrupted()) throw new IOException("USB startup cancelled.");
        UsbDevice device = resolve(manager, identity);
        if (device == null) throw new IOException("USB device changed. Select the board again.");
        if (!manager.hasPermission(device)) throw new IOException("Allow USB access to this board.");
        return device;
    }

    static BoardUsb open(UsbManager manager, String identity, Consumer<byte[]> receive,
                         Consumer<Exception> failure) throws IOException {
        UsbDeviceConnection connection = null;
        UsbSerialPort port = null;
        BoardUsb board = null;
        try {
            UsbDevice device = selected(manager, identity);
            connection = manager.openDevice(device);
            if (connection == null) throw new IOException("Cannot open the USB device. Check the cable.");

            // Recheck the actual handle before even the driver's setup transfers.
            device = selected(manager, identity);
            byte[] raw = connection.getRawDescriptors();
            if (raw == null || raw.length < 18 || raw[0] != 18 || raw[1] != 1) {
                throw new IOException("Cannot verify the connected USB device.");
            }
            ByteBuffer descriptor = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN);
            if ((descriptor.getShort(8) & 0xffff) != device.getVendorId()
                    || (descriptor.getShort(10) & 0xffff) != device.getProductId()) {
                throw new IOException("USB device changed. Select the board again.");
            }

            port = driver(device).getPorts().get(0);
            port.open(connection);
            connection = null; // The open port now owns the connection.
            port.setParameters(9600, 8, UsbSerialPort.STOPBITS_1, UsbSerialPort.PARITY_NONE);
            port.setFlowControl(UsbSerialPort.FlowControl.NONE);
            port.setDTR(true);
            port.setRTS(true);
            selected(manager, identity);
            board = new BoardUsb(port, receive, failure);
            board.start();
            return board;
        } catch (IOException | RuntimeException error) {
            if (board != null) board.close();
            else if (port != null) closePort(port);
            if (connection != null) connection.close();
            if (error instanceof IOException) throw (IOException) error;
            throw new IOException("Cannot start USB recording. Check permission and reconnect.", error);
        }
    }

    private BoardUsb(UsbSerialPort port, Consumer<byte[]> receive, Consumer<Exception> failure) {
        this.port = port;
        io = new SerialInputOutputManager(port, new SerialInputOutputManager.Listener() {
            @Override public void onNewData(byte[] bytes) {
                // SerialInputOutputManager hands over a fresh array for every read.
                if (!closed) receive.accept(bytes);
            }

            @Override public void onRunError(Exception error) {
                synchronized (BoardUsb.this) {
                    if (closed) return;
                    close();
                }
                failure.accept(error);
            }
        });
        io.setThreadPriority(Process.THREAD_PRIORITY_DEFAULT);
        io.setReadBufferSize(512);
    }

    private synchronized void start() {
        io.start();
    }

    synchronized void write(int value) throws IOException {
        if (closed) throw new IOException("USB connection closed.");
        if (value < 0 || value > 255) throw new IllegalArgumentException("Expected a single byte.");
        try {
            port.write(new byte[] {(byte) value}, 1000);
        } catch (RuntimeException error) {
            throw new IOException("USB command failed. Check the cable.", error);
        }
    }

    private static void closePort(UsbSerialPort port) {
        try {
            port.close();
        } catch (IOException | RuntimeException ignored) {
            // A failed open or a physical detach may already have closed it.
        }
    }

    @Override public synchronized void close() {
        if (closed) return;
        closed = true;
        io.setListener(null);
        io.stop();
        closePort(port); // stop() alone cannot wake a blocking USB read.
    }
}
