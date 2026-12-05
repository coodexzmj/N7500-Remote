package org.radio.n7500gateway;

import android.content.Context;
import android.util.Base64;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class SecurePrefs {
    private static final String KEY_ALIAS = "n7500-token";
    private static final String PREFS = "gateway";

    private static SecretKey key() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore"); ks.load(null);
        if (!ks.containsAlias(KEY_ALIAS)) {
            KeyGenerator gen = KeyGenerator.getInstance("AES", "AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            gen.generateKey();
        }
        return (SecretKey) ks.getKey(KEY_ALIAS, null);
    }

    static void save(Context ctx, String preferenceKey, String secret) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.ENCRYPT_MODE, key());
        String encoded = Base64.encodeToString(c.getIV(), Base64.NO_WRAP) + ":" +
            Base64.encodeToString(c.doFinal(secret.getBytes(StandardCharsets.UTF_8)), Base64.NO_WRAP);
        ctx.getSharedPreferences(PREFS, 0).edit().putString(preferenceKey, encoded).commit();
    }

    static String load(Context ctx, String preferenceKey) throws Exception {
        String stored = ctx.getSharedPreferences(PREFS, 0).getString(preferenceKey, "");
        if (stored.isEmpty()) return "";
        String[] parts = stored.split(":", 2);
        if (parts.length != 2) throw new IllegalArgumentException("加密设置已损坏");
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
        return new String(c.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
    }

    static void saveToken(Context ctx, String token) throws Exception { save(ctx, "token", token); }
    static String token(Context ctx) throws Exception { return load(ctx, "token"); }
    static void saveControlToken(Context ctx, String token) throws Exception { save(ctx, "controlToken", token); }
    static String controlToken(Context ctx) throws Exception { return load(ctx, "controlToken"); }
}
