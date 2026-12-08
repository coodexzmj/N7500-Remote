package org.radio.n7500gateway;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

/**
 * Brings the box back up after a reboot: the Python server first, then the
 * Bluetooth gateway, so the web console answers without touching the phone.
 */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? "" : intent.getAction();
        if (!Intent.ACTION_BOOT_COMPLETED.equals(action)
                && !"android.intent.action.QUICKBOOT_POWERON".equals(action)) {
            return;
        }
        final Context app = context.getApplicationContext();
        new Thread(() -> {
            if (ServerControl.autostart(app)) ServerControl.start(app);
            startGatewayIfConfigured(app);
        }, "n7500-boot").start();
    }

    /** Mirrors MainActivity.startGateway(): only when a device and secret are saved. */
    private static void startGatewayIfConfigured(Context context) {
        try {
            String url = context.getSharedPreferences("gateway", 0).getString("url", "");
            String device = context.getSharedPreferences("gateway", 0).getString("device", "");
            String secret = SecurePrefs.token(context);
            if (url == null || url.isEmpty() || device == null || device.isEmpty()) return;
            if (secret == null || secret.length() < 6) return;
            Intent service = new Intent(context, GatewayService.class);
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(service);
            else context.startService(service);
        } catch (Exception ignored) {
            // A missing pairing simply means the user starts the gateway by hand.
        }
    }
}
