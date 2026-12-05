package org.radio.n7500gateway;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.os.*;
import android.text.InputFilter;
import android.text.InputType;
import android.view.View;
import android.widget.*;
import java.net.URI;
import java.util.*;

public class MainActivity extends Activity {
    private EditText url, token;
    private Spinner devices;
    private TextView status;
    private final List<BluetoothDevice> paired = new ArrayList<>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable refresh = new Runnable() { public void run() { status.setText(GatewayService.status); handler.postDelayed(this, 1000); } };

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout layout = new LinearLayout(this); layout.setOrientation(LinearLayout.VERTICAL); layout.setPadding(28,40,28,28);
        ScrollView scroll = new ScrollView(this); scroll.addView(layout); setContentView(scroll);
        text(layout, "N7500 远程网关", 28);
        text(layout, "蓝牙电台 → 本机 → N1 网关服务器\n版本 0.2.0-n1 · 局域网 / Tailscale 直连", 15);
        text(layout, "服务器地址", 16); url = edit(layout, "wss://your-tailnet-host.ts.net/gateway", false);
        text(layout, "网关密钥（GATEWAY_TOKEN）", 16); token = edit(layout, "输入 6～32 位网关密钥", true);
        text(layout, "已配对电台", 16); devices = new Spinner(this); layout.addView(devices);
        button(layout, "刷新已配对设备 / 申请权限", v -> permissions());
        button(layout, "保存并启动网关", v -> startGateway());
        button(layout, "停止网关并释放 PTT", v -> stopService(new Intent(this, GatewayService.class)));
        button(layout, "打开系统蓝牙配对", v -> startActivity(new Intent(android.provider.Settings.ACTION_BLUETOOTH_SETTINGS)));
        status = text(layout, GatewayService.status, 16);
        text(layout, "先在系统设置中配对 N7500，然后退出 HT 的电台连接。保持手机供电，并在系统电池设置中允许本网关后台运行。\n\n本机只转发电台的蓝牙音频，不录制手机麦克风。远程讲话使用网页所在设备的麦克风。", 14);
        var prefs = getSharedPreferences("gateway", 0); url.setText(prefs.getString("url", ""));
        try { token.setText(SecurePrefs.token(this)); } catch (Exception e) { status.setText("密钥读取失败，请重新输入。"); }
        permissions();
    }
    private TextView text(LinearLayout l, String s, int size) { TextView t = new TextView(this); t.setText(s); t.setTextSize(size); t.setPadding(0,12,0,12); l.addView(t); return t; }
    private EditText edit(LinearLayout l, String hint, boolean secret) { EditText e = new EditText(this); e.setHint(hint); e.setSingleLine(true); e.setInputType(secret ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI); if (secret) e.setFilters(new InputFilter[]{new InputFilter.LengthFilter(32)}); l.addView(e); return e; }
    private void button(LinearLayout l, String s, View.OnClickListener fn) { Button b = new Button(this); b.setText(s); b.setOnClickListener(fn); l.addView(b); }
    private boolean allowed() { return Build.VERSION.SDK_INT < 31 || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED; }
    private void permissions() {
        List<String> list = new ArrayList<>();
        if (!allowed()) list.add(Manifest.permission.BLUETOOTH_CONNECT);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) list.add(Manifest.permission.POST_NOTIFICATIONS);
        if (!list.isEmpty()) requestPermissions(list.toArray(new String[0]), 1); else loadDevices();
    }
    @Override public void onRequestPermissionsResult(int r, String[] p, int[] g) { super.onRequestPermissionsResult(r,p,g); if (allowed()) loadDevices(); }
    @SuppressWarnings("MissingPermission") private void loadDevices() {
        if (!allowed()) return;
        BluetoothAdapter adapter = getSystemService(BluetoothManager.class).getAdapter(); paired.clear();
        if (adapter != null && adapter.isEnabled()) paired.addAll(adapter.getBondedDevices());
        paired.sort(Comparator.comparing(BluetoothDevice::getAddress));
        List<String> labels = new ArrayList<>(); for (BluetoothDevice d : paired) labels.add(d.getName() + " · " + d.getAddress());
        if (labels.isEmpty()) labels.add("请先启用蓝牙并在系统设置配对 N7500");
        devices.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, labels));
        String selected = getSharedPreferences("gateway", 0).getString("device", "");
        for (int i=0; i<paired.size(); i++) if (paired.get(i).getAddress().equals(selected)) devices.setSelection(i);
    }
    private void startGateway() {
        try {
            URI uri = URI.create(url.getText().toString().trim());
            if (!"wss".equals(uri.getScheme()) || uri.getHost()==null || uri.getUserInfo()!=null || uri.getQuery()!=null || uri.getFragment()!=null || !"/gateway".equals(uri.getPath())) throw new Exception("地址须为 wss://你的域名/gateway");
            String secret = token.getText().toString().trim();
            if (secret.length()<6 || secret.length()>32) throw new Exception("网关密钥长度必须为 6～32 位");
            int pos = devices.getSelectedItemPosition();
            if (!allowed() || pos<0 || pos>=paired.size()) throw new Exception("请先授予蓝牙权限并选择电台");
            if (GatewayService.running) throw new Exception("网关正在运行，请先停止再修改设置");
            SecurePrefs.saveToken(this, secret);
            getSharedPreferences("gateway", 0).edit().putString("url", uri.toString()).putString("device", paired.get(pos).getAddress()).apply();
            startForegroundService(new Intent(this, GatewayService.class));
        } catch (Exception e) { Toast.makeText(this, e.getMessage(), Toast.LENGTH_LONG).show(); }
    }
    @Override protected void onResume() { super.onResume(); handler.post(refresh); }
    @Override protected void onPause() { super.onPause(); handler.removeCallbacks(refresh); }
}
