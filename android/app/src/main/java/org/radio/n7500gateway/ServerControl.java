package org.radio.n7500gateway;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

/**
 * Starts and stops the Python server that lives next to the gateway on the same
 * Android device. Everything goes through root, because the server runs inside a
 * proot rootfs under /data.
 */
final class ServerControl {
    static final String PREFS = "server";
    static final String KEY_DIR = "dir";
    static final String KEY_AUTOSTART = "autostart";
    static final String DEFAULT_DIR = "/data/n7500-server";
    static final int PORT = 8081;

    private ServerControl() {
    }

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, 0);
    }

    static String dir(Context context) {
        String value = prefs(context).getString(KEY_DIR, DEFAULT_DIR);
        return value == null || value.trim().isEmpty() ? DEFAULT_DIR : value.trim();
    }

    static boolean autostart(Context context) {
        return prefs(context).getBoolean(KEY_AUTOSTART, false);
    }

    /** Cheap liveness probe: is anything listening on the server port? */
    static boolean isUp() {
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress("127.0.0.1", PORT), 400);
            return true;
        } catch (Exception exc) {
            return false;
        }
    }

    /** Runs a shell command as root and returns combined stdout/stderr. */
    static String shell(String command) {
        Process process = null;
        try {
            process = new ProcessBuilder("su", "-c", command)
                    .redirectErrorStream(true)
                    .start();
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            try (InputStream input = process.getInputStream()) {
                byte[] chunk = new byte[4096];
                int read;
                long deadline = System.currentTimeMillis() + 20000;
                while ((read = input.read(chunk)) != -1) {
                    buffer.write(chunk, 0, read);
                    if (System.currentTimeMillis() > deadline) break;
                }
            }
            process.waitFor(5, TimeUnit.SECONDS);
            return buffer.toString(StandardCharsets.UTF_8.name()).trim();
        } catch (Exception exc) {
            return "执行失败：" + exc.getMessage();
        } finally {
            if (process != null) process.destroy();
        }
    }

    static String start(Context context) {
        String dir = dir(context);
        String out = shell("sh " + dir + "/start.sh 2>&1");
        waitUntilUp();
        return out;
    }

    static String stop(Context context) {
        String dir = dir(context);
        String out = shell("sh " + dir + "/stop.sh 2>&1");
        for (int i = 0; i < 20 && isUp(); i++) sleep(150);
        return out;
    }

    static String restart(Context context) {
        stop(context);
        return start(context);
    }

    static String logTail(Context context) {
        String dir = dir(context);
        String out = shell("tail -n 80 " + dir + "/rootfs/opt/n7500/server.log 2>&1");
        return out.isEmpty() ? "（日志为空）" : out;
    }

    /** Blocks briefly so the UI can report a settled state. */
    private static void waitUntilUp() {
        for (int i = 0; i < 30 && !isUp(); i++) sleep(200);
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }

    static String describe(Context context) {
        return isUp()
                ? "运行中 · 127.0.0.1:" + PORT
                : "未运行 · 点“启动服务端”拉起（目录 " + dir(context) + "）";
    }
}
