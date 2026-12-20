package cc.btmusic.sender;

import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Minimal OBEX Object Push (OPP) client: CONNECT, one PUT per file, DISCONNECT.
 * The Cardputer side is BlueZ obexd, the same server Android's own "Share > Bluetooth" talks to.
 */
final class ObexPush {
    interface Progress {
        /** Bytes of the current file sent so far. Return false to cancel. */
        boolean onBytes(long sent);
    }

    static final class RejectedException extends IOException {
        RejectedException(String msg) { super(msg); }
    }

    private static final int OP_CONNECT = 0x80;
    private static final int OP_DISCONNECT = 0x81;
    private static final int OP_PUT = 0x02;
    private static final int OP_PUT_FINAL = 0x82;
    private static final int RSP_CONTINUE = 0x90;
    private static final int RSP_SUCCESS = 0xA0;
    private static final int HDR_NAME = 0x01;
    private static final int HDR_TYPE = 0x42;
    private static final int HDR_LENGTH = 0xC3;
    private static final int HDR_BODY = 0x48;
    private static final int HDR_END_BODY = 0x49;
    private static final int OUR_MTU = 16384;

    private final DataInputStream in;
    private final OutputStream out;
    private int mtu = 255;

    ObexPush(InputStream in, OutputStream out) {
        this.in = new DataInputStream(in);
        this.out = out;
    }

    void connect() throws IOException {
        byte[] pkt = {(byte) OP_CONNECT, 0, 7, 0x10, 0x00, (byte) (OUR_MTU >> 8), (byte) OUR_MTU};
        out.write(pkt);
        out.flush();
        byte[] rsp = readResponse();
        if ((rsp[0] & 0xFF) != RSP_SUCCESS) throw new IOException("OBEX connect refused: " + code(rsp[0]));
        if (rsp.length >= 7) {
            int server = ((rsp[5] & 0xFF) << 8) | (rsp[6] & 0xFF);
            mtu = Math.max(255, Math.min(server, OUR_MTU));
        }
    }

    void disconnect() {
        try {
            out.write(new byte[]{(byte) OP_DISCONNECT, 0, 3});
            out.flush();
            readResponse();
        } catch (IOException ignored) {
        }
    }

    void put(String name, String type, long length, InputStream data, Progress progress) throws IOException {
        ByteArrayOutputStream headers = new ByteArrayOutputStream();
        writeUnicode(headers, HDR_NAME, name);
        if (type != null && !type.isEmpty()) writeAscii(headers, HDR_TYPE, type);
        if (length >= 0 && length <= 0xFFFFFFFFL) {
            headers.write(HDR_LENGTH);
            headers.write((int) (length >>> 24));
            headers.write((int) (length >>> 16));
            headers.write((int) (length >>> 8));
            headers.write((int) length);
        }
        byte[] rsp = send(OP_PUT, headers.toByteArray());
        int code = rsp[0] & 0xFF;
        if (code == RSP_SUCCESS) return; // server took it with no body (empty file)
        if (code != RSP_CONTINUE) throw new RejectedException("Cardputer said no (" + code(rsp[0]) + ")");

        int chunk = mtu - 3 - 3;
        byte[] cur = readChunk(data, chunk);
        long sent = 0;
        while (true) {
            byte[] next = cur.length < chunk ? new byte[0] : readChunk(data, chunk);
            boolean last = next.length == 0;
            byte[] body = new byte[3 + cur.length];
            body[0] = (byte) (last ? HDR_END_BODY : HDR_BODY);
            body[1] = (byte) ((cur.length + 3) >> 8);
            body[2] = (byte) (cur.length + 3);
            System.arraycopy(cur, 0, body, 3, cur.length);
            rsp = send(last ? OP_PUT_FINAL : OP_PUT, body);
            code = rsp[0] & 0xFF;
            sent += cur.length;
            if (progress != null && !progress.onBytes(sent)) throw new IOException("Cancelled");
            if (last) {
                if (code != RSP_SUCCESS) throw new IOException("Transfer failed: " + code(rsp[0]));
                return;
            }
            if (code != RSP_CONTINUE) throw new RejectedException("Transfer stopped: " + code(rsp[0]));
            cur = next;
        }
    }

    private byte[] send(int opcode, byte[] payload) throws IOException {
        int len = 3 + payload.length;
        byte[] pkt = new byte[len];
        pkt[0] = (byte) opcode;
        pkt[1] = (byte) (len >> 8);
        pkt[2] = (byte) len;
        System.arraycopy(payload, 0, pkt, 3, payload.length);
        out.write(pkt);
        out.flush();
        return readResponse();
    }

    private byte[] readResponse() throws IOException {
        int op = in.readUnsignedByte();
        int len = in.readUnsignedShort();
        if (len < 3) throw new IOException("Bad OBEX packet");
        byte[] r = new byte[len];
        r[0] = (byte) op;
        r[1] = (byte) (len >> 8);
        r[2] = (byte) len;
        in.readFully(r, 3, len - 3);
        return r;
    }

    private static byte[] readChunk(InputStream data, int max) throws IOException {
        byte[] buf = new byte[max];
        int n = 0;
        while (n < max) {
            int r = data.read(buf, n, max - n);
            if (r < 0) break;
            n += r;
        }
        if (n == max) return buf;
        byte[] out = new byte[n];
        System.arraycopy(buf, 0, out, 0, n);
        return out;
    }

    private static void writeUnicode(ByteArrayOutputStream o, int id, String s) {
        byte[] b = s.getBytes(StandardCharsets.UTF_16BE);
        int len = 3 + b.length + 2;
        o.write(id);
        o.write(len >> 8);
        o.write(len);
        o.write(b, 0, b.length);
        o.write(0);
        o.write(0);
    }

    private static void writeAscii(ByteArrayOutputStream o, int id, String s) {
        byte[] b = s.getBytes(StandardCharsets.US_ASCII);
        int len = 3 + b.length + 1;
        o.write(id);
        o.write(len >> 8);
        o.write(len);
        o.write(b, 0, b.length);
        o.write(0);
    }

    private static String code(byte b) {
        return String.format("0x%02X", b & 0xFF);
    }
}
