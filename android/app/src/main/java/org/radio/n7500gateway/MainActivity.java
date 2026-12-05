package org.radio.n7500gateway;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputFilter;
import android.text.InputType;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.net.URI;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

public class MainActivity extends Activity {
    private EditText url, token, controlToken, newControlToken, confirmControlToken;
    private Spinner devices;
    private TextView status, adminStatus, txStatus, tailscaleStatus, tailscaleAddress;
    private Switch txToggle;
    private Button adminLogin, controlSave, txApply, tsLogin, tsServe, tsOpenLogin, tsOpenServe;
    private final List<BluetoothDevice> paired = new ArrayList<>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Runnable refresh = new Runnable() {
        public void run() { status.setText(GatewayService.status); handler.postDelayed(this, 1000); }
    };

    private N1ApiClient apiClient;
    private URI apiUri;
    private volatile boolean adminBusy;
    private boolean adminLoggedIn, txStateKnown, lastTxEnabled;
    private boolean tsInstalled, tsRunning, tsOnline, tsServeEnabled;
    private String serveUrl = "";
    private volatile String tailscaleLoginUrl = "";
    private long lastAdminRefresh;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(26, 34, 26, 30);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(layout);
        setContentView(scroll);

        text(layout, "N7500 蓝牙网关", 27, true);
        text(layout, "安卓 APK " + versionName() + " · 蓝牙电台与 N1 私有链路", 14, false);

        section(layout, "服务器与蓝牙网关");
        text(layout, "服务器地址", 15, true);
        url = edit(layout, "ws://127.0.0.1:8081/gateway", false, 120);
        text(layout, "网关密钥（GATEWAY_TOKEN）", 15, true);
        token = edit(layout, "输入 6～32 位网关密钥", true, 32);
        text(layout, "已配对电台", 15, true);
        devices = new Spinner(this);
        layout.addView(devices);
        button(layout, "刷新已配对设备 / 申请权限", v -> permissions());
        button(layout, "保存并启动网关", v -> startGateway());
        button(layout, "停止网关并释放 PTT", v -> stopService(new Intent(this, GatewayService.class)));
        button(layout, "打开系统蓝牙配对", v -> startActivity(new Intent(android.provider.Settings.ACTION_BLUETOOTH_SETTINGS)));
        status = text(layout, GatewayService.status, 15, false);
        text(layout, "先在系统设置中配对 N7500，然后退出 HT 的电台连接。保持手机供电，并在系统电池设置中允许本网关后台运行。\n\n本机只转发电台的蓝牙音频，不录制手机麦克风。远程讲话使用网页所在设备的麦克风。", 13, false);

        section(layout, "控制台访问密钥");
        text(layout, "登录 N1 远程操作界面", 15, true);
        controlToken = edit(layout, "输入 CONTROL_TOKEN（6～32 位）", true, 32);
        text(layout, "密钥只用于调用 N1 现有登录接口；登录成功后保存在安卓 Keystore 加密存储中。", 13, false);
        adminLogin = button(layout, "登录 N1 / 刷新状态", v -> refreshAdmin());
        button(layout, "打开 N1 本机操作页面", v -> openLocalConsole());
        adminStatus = text(layout, "尚未登录 N1 控制台", 14, false);
        text(layout, "修改控制台密钥", 15, true);
        newControlToken = edit(layout, "新控制台密钥 6～32 位", true, 32);
        confirmControlToken = edit(layout, "再次输入新控制台密钥", true, 32);
        controlSave = button(layout, "保存新控制台密钥", v -> changeControlToken());
        text(layout, "修改需要先登录。成功后其他已登录网页会退出，本 APK 当前会话和网页当前会话保持登录。", 13, false);

        section(layout, "发射许可");
        text(layout, "真实发射开关由 N1 本机保存。此处只调用现有设置接口，不直接发送 PTT。", 14, false);
        txToggle = new Switch(this);
        txToggle.setText("允许网页使用者发起真实发射");
        layout.addView(txToggle);
        txApply = button(layout, "应用发射许可", v -> applyTx());
        txStatus = text(layout, "登录 N1 后读取当前许可状态", 14, false);

        section(layout, "Tailscale");
        text(layout, "状态查询、一次性登录和 Serve 启用均在 N1 执行；仅使用私有 Tailnet，不启用 Funnel。", 14, false);
        tailscaleStatus = text(layout, "登录 N1 后读取 Tailscale 状态", 14, false);
        tailscaleAddress = text(layout, "", 13, false);
        tsLogin = button(layout, "生成并打开 Tailscale 登录页", v -> tailscaleLogin());
        tsOpenLogin = button(layout, "再次打开本次登录页", v -> openTailscaleLogin());
        tsOpenLogin.setVisibility(View.GONE);
        tsServe = button(layout, "启用 Tailscale 网页访问（Serve）", v -> tailscaleServe());
        tsOpenServe = button(layout, "打开 Tailscale Serve 地址", v -> openServeAddress());
        text(layout, "一次性登录链接只保留在当前 APK 进程内存中，不显示、不写入日志或本地文件。", 13, false);

        var prefs = getSharedPreferences("gateway", 0);
        url.setText(prefs.getString("url", ""));
        try { token.setText(SecurePrefs.token(this)); }
        catch (Exception e) { status.setText("网关密钥读取失败，请重新输入。"); }
        try { controlToken.setText(SecurePrefs.controlToken(this)); }
        catch (Exception e) { adminStatus.setText("控制台密钥读取失败，请重新输入。"); }
        permissions();
    }

    private String versionName() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
        catch (Exception exc) { return ""; }
    }

    private TextView text(LinearLayout layout, String value, int size, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setPadding(0, 7, 0, 7);
        if (bold) view.setTypeface(Typeface.DEFAULT_BOLD);
        layout.addView(view);
        return view;
    }

    private void section(LinearLayout layout, String title) {
        View divider = new View(this);
        divider.setBackgroundColor(Color.rgb(215, 215, 220));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 1);
        params.setMargins(0, 26, 0, 8);
        layout.addView(divider, params);
        text(layout, title, 20, true);
    }

    private EditText edit(LinearLayout layout, String hint, boolean secret, int maxLength) {
        EditText view = new EditText(this);
        view.setHint(hint);
        view.setSingleLine(true);
        view.setInputType(secret
            ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
            : InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        view.setFilters(new InputFilter[]{new InputFilter.LengthFilter(maxLength)});
        layout.addView(view);
        return view;
    }

    private Button button(LinearLayout layout, String value, View.OnClickListener listener) {
        Button view = new Button(this);
        view.setText(value);
        view.setAllCaps(false);
        view.setOnClickListener(listener);
        layout.addView(view);
        return view;
    }

    private boolean allowed() {
        return Build.VERSION.SDK_INT < 31 || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private void permissions() {
        List<String> list = new ArrayList<>();
        if (!allowed()) list.add(Manifest.permission.BLUETOOTH_CONNECT);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            list.add(Manifest.permission.POST_NOTIFICATIONS);
        }
        if (!list.isEmpty()) requestPermissions(list.toArray(new String[0]), 1);
        else loadDevices();
    }

    @Override public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(requestCode, permissions, grants);
        if (allowed()) loadDevices();
    }

    @SuppressWarnings("MissingPermission") private void loadDevices() {
        if (!allowed()) return;
        BluetoothAdapter adapter = getSystemService(BluetoothManager.class).getAdapter();
        paired.clear();
        if (adapter != null && adapter.isEnabled()) paired.addAll(adapter.getBondedDevices());
        paired.sort(Comparator.comparing(BluetoothDevice::getAddress));
        List<String> labels = new ArrayList<>();
        for (BluetoothDevice device : paired) labels.add(device.getName() + " · " + device.getAddress());
        if (labels.isEmpty()) labels.add("请先启用蓝牙并在系统设置配对 N7500");
        devices.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, labels));
        String selected = getSharedPreferences("gateway", 0).getString("device", "");
        for (int i = 0; i < paired.size(); i++) {
            if (paired.get(i).getAddress().equals(selected)) devices.setSelection(i);
        }
    }

    private void startGateway() {
        try {
            URI uri = N1ApiClient.parseGateway(url.getText().toString());
            String secret = token.getText().toString().trim();
            if (secret.length() < 6 || secret.length() > 32) throw new Exception("网关密钥长度必须为 6～32 位");
            int position = devices.getSelectedItemPosition();
            if (!allowed() || position < 0 || position >= paired.size()) throw new Exception("请先授予蓝牙权限并选择电台");
            if (GatewayService.running) throw new Exception("网关正在运行，请先停止再修改设置");
            SecurePrefs.saveToken(this, secret);
            getSharedPreferences("gateway", 0).edit()
                .putString("url", uri.toString())
                .putString("device", paired.get(position).getAddress())
                .apply();
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(new Intent(this, GatewayService.class));
            else startService(new Intent(this, GatewayService.class));
        } catch (Exception exc) {
            Toast.makeText(this, exc.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private N1ApiClient currentApi() throws Exception {
        URI uri = N1ApiClient.parseGateway(url.getText().toString());
        if (apiClient == null || apiUri == null || !apiUri.equals(uri)) {
            apiClient = new N1ApiClient(uri.toString());
            apiUri = uri;
            tailscaleLoginUrl = "";
            tsOpenLogin.setVisibility(View.GONE);
        }
        return apiClient;
    }

    private N1ApiClient apiForOperation() {
        try {
            return currentApi();
        } catch (Exception exc) {
            showAdminError(exc);
            return null;
        }
    }

    private String currentControlToken() {
        return controlToken.getText().toString().trim();
    }

    private boolean rememberControlToken(String value) {
        try { SecurePrefs.saveControlToken(this, value); return true; }
        catch (Exception ignored) { return false; }
    }

    private void beginAdminOperation(String message) {
        if (adminBusy) return;
        adminBusy = true;
        adminStatus.setText(message);
        lastAdminRefresh = SystemClock.elapsedRealtime();
        updateAdminButtons();
    }

    private void openLocalConsole() {
        String secret = currentControlToken();
        if (secret.length() < 6 || secret.length() > 32 || hasWhitespace(secret)) {
            Toast.makeText(this, "请先输入有效的 6～32 位控制台访问密钥", Toast.LENGTH_LONG).show();
            return;
        }
        rememberControlToken(secret);
        startActivity(new Intent(this, LocalConsoleActivity.class)
            .putExtra(LocalConsoleActivity.CONTROL_TOKEN, secret));
    }

    private void refreshAdmin() {
        if (adminBusy) return;
        String secret = currentControlToken();
        if (secret.length() < 6 || secret.length() > 32) {
            adminStatus.setText("请先输入 6～32 位 N1 控制台访问密钥。");
            return;
        }
        beginAdminOperation("正在登录 N1 并读取系统状态…");
        N1ApiClient client = apiForOperation();
        if (client == null) {
            adminBusy = false;
            updateAdminButtons();
            return;
        }
        runAsync(() -> {
            client.login(secret);
            JSONObject state = client.system();
            state.put("_token_saved", rememberControlToken(secret));
            return state;
        }, this::renderSystem);
    }

    private void renderSystem(JSONObject data) {
        adminLoggedIn = true;
        JSONObject server = data.optJSONObject("server");
        JSONObject gateway = data.optJSONObject("gateway");
        JSONObject radio = data.optJSONObject("radio");
        JSONObject tailscale = data.optJSONObject("tailscale");
        String version = server == null ? "—" : server.optString("version", "—");
        String summary = "已登录 N1";
        if (server != null) summary += " · 服务 " + version + " · 已运行 " + uptime(server.optLong("uptime_seconds", 0));
        if (gateway != null) summary += "\n蓝牙网关：" + (gateway.optBoolean("ready") ? "电台在线" : gateway.optBoolean("connected") ? "正在初始化" : "离线");
        if (radio != null) summary += " · 自动录音：" + (radio.optBoolean("recording") ? "开启" : "关闭");
        adminStatus.setText(summary + (data.optBoolean("_token_saved", true) ? "" : "\n注意：本机 Keystore 未能保存登录密钥，下次启动需重新输入。"));

        lastTxEnabled = radio != null && radio.optBoolean("tx_enabled");
        txStateKnown = radio != null;
        txToggle.setChecked(lastTxEnabled);
        txStatus.setText(txStateKnown
            ? (lastTxEnabled ? "真实发射已授权；仍需由使用者手动按下 PTT 才会发射。" : "真实发射已关闭，当前只能收听和设置。")
            : "N1 未返回发射许可状态。");

        renderTailscale(tailscale == null ? new JSONObject() : tailscale);
        updateAdminButtons();
    }

    private static String uptime(long seconds) {
        long minutes = Math.max(0, seconds) / 60;
        if (minutes < 60) return minutes + " 分钟";
        long hours = minutes / 60;
        if (hours < 24) return hours + " 小时 " + (minutes % 60) + " 分";
        return hours / 24 + " 天 " + (hours % 24) + " 小时";
    }

    private void renderTailscale(JSONObject ts) {
        tsInstalled = ts.optBoolean("installed");
        tsRunning = ts.optBoolean("running");
        tsOnline = ts.optBoolean("online");
        tsServeEnabled = ts.optBoolean("serve_enabled");
        if (tsOnline) tailscaleLoginUrl = "";
        serveUrl = ts.optString("serve_url", "");
        String label = !tsInstalled ? "未安装" : !tsRunning ? "服务未运行"
            : tsOnline ? "在线" : ts.optString("state_label", ts.optString("backend_state", "未连接"));
        if (ts.optBoolean("login_pending")) label += " · 等待登录";
        String detail = "状态：" + label;
        String hostname = ts.optString("hostname", "");
        String dns = ts.optString("dns_name", "");
        if (!hostname.isEmpty()) detail += "\n设备名称：" + hostname;
        if (!dns.isEmpty()) detail += "\nTailnet 域名：" + dns;
        String[] ips = array(ts, "ips");
        if (ips.length > 0) detail += "\nTailnet 地址：" + String.join("、", ips);
        detail += "\nServe：" + (tsServeEnabled ? "已启用" : "未启用");
        String error = ts.optString("error", "");
        if (!error.isEmpty()) detail += "\n错误：" + error;
        tailscaleStatus.setText(detail);
        tailscaleAddress.setText(serveUrl.isEmpty() ? "" : "Serve 地址：" + serveUrl);
        tsOpenLogin.setVisibility(tailscaleLoginUrl.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private static String[] array(JSONObject object, String key) {
        var array = object.optJSONArray(key);
        if (array == null) return new String[0];
        List<String> values = new ArrayList<>();
        for (int i = 0; i < array.length(); i++) {
            String value = array.optString(i, "");
            if (!value.isEmpty()) values.add(value);
        }
        return values.toArray(new String[0]);
    }

    private void updateAdminButtons() {
        adminLogin.setEnabled(!adminBusy);
        controlSave.setEnabled(!adminBusy && adminLoggedIn);
        txToggle.setEnabled(!adminBusy && adminLoggedIn && txStateKnown);
        txApply.setEnabled(!adminBusy && adminLoggedIn && txStateKnown);
        tsLogin.setEnabled(!adminBusy && adminLoggedIn && tsInstalled && tsRunning && !tsOnline);
        tsOpenLogin.setEnabled(!adminBusy && adminLoggedIn && !tailscaleLoginUrl.isEmpty());
        tsServe.setEnabled(!adminBusy && adminLoggedIn && tsOnline && !tsServeEnabled);
        tsOpenServe.setEnabled(!adminBusy && adminLoggedIn && !serveUrl.isEmpty());
    }

    private void changeControlToken() {
        if (adminBusy) return;
        if (!adminLoggedIn) { Toast.makeText(this, "请先登录 N1 控制台", Toast.LENGTH_LONG).show(); return; }
        String current = currentControlToken();
        String next = newControlToken.getText().toString();
        String confirmed = confirmControlToken.getText().toString();
        if (next.length() < 6 || next.length() > 32) { Toast.makeText(this, "新密钥必须为 6～32 位", Toast.LENGTH_LONG).show(); return; }
        if (hasWhitespace(next)) { Toast.makeText(this, "新密钥不能包含空格或换行", Toast.LENGTH_LONG).show(); return; }
        if (!next.equals(confirmed)) { Toast.makeText(this, "两次输入的新密钥不一致", Toast.LENGTH_LONG).show(); return; }
        beginAdminOperation("正在验证当前登录并保存新控制台密钥…");
        N1ApiClient client = apiForOperation();
        if (client == null) {
            adminBusy = false;
            updateAdminButtons();
            return;
        }
        runAsync(() -> {
            client.login(current);
            JSONObject result = client.updateControlToken(next);
            result.put("_token_saved", rememberControlToken(next));
            return result;
        }, result -> {
            controlToken.setText(next);
            newControlToken.setText("");
            confirmControlToken.setText("");
            adminStatus.setText(result.optString("message", "控制台密钥已更新") +
                (result.optBoolean("_token_saved", true) ? "" : "\n注意：新密钥未能安全写入本机，请重新输入。"));
        });
    }

    private static boolean hasWhitespace(String value) {
        for (int i = 0; i < value.length(); i++) if (Character.isWhitespace(value.charAt(i))) return true;
        return false;
    }

    private void applyTx() {
        if (adminBusy || !adminLoggedIn || !txStateKnown) return;
        boolean requested = txToggle.isChecked();
        if (requested && !lastTxEnabled) {
            new AlertDialog.Builder(this)
                .setTitle("确认开启真实发射许可？")
                .setMessage("开启后，任何已获网页授权的使用者仍须手动按下 PTT 才会发射；APK 本身不发送 PTT。请确保当前频率和许可条件允许发射。")
                .setNegativeButton("取消", (dialog, which) -> txToggle.setChecked(lastTxEnabled))
                .setPositiveButton("确认开启", (dialog, which) -> submitTx(true))
                .show();
        } else {
            submitTx(requested);
        }
    }

    private void submitTx(boolean enabled) {
        beginAdminOperation(enabled ? "正在开启真实发射许可…" : "正在关闭真实发射许可…");
        String secret = currentControlToken();
        N1ApiClient client = apiForOperation();
        if (client == null) {
            adminBusy = false;
            updateAdminButtons();
            return;
        }
        runAsync(() -> {
            client.login(secret);
            return client.updateTx(enabled);
        }, result -> {
            lastTxEnabled = result.optBoolean("tx_enabled", enabled);
            txToggle.setChecked(lastTxEnabled);
            txStatus.setText(lastTxEnabled
                ? "真实发射已授权；仍需由使用者手动按下 PTT 才会发射。"
                : "真实发射已关闭，当前只能收听和设置。");
            adminStatus.setText(result.optString("message", "发射许可已更新"));
        });
    }

    private void tailscaleLogin() {
        if (adminBusy || !adminLoggedIn) return;
        beginAdminOperation("正在请求 Tailscale 一次性登录链接…");
        String secret = currentControlToken();
        N1ApiClient client = apiForOperation();
        if (client == null) {
            adminBusy = false;
            updateAdminButtons();
            return;
        }
        runAsync(() -> {
            client.login(secret);
            return client.tailscaleLogin();
        }, result -> {
            JSONObject ts = result.optJSONObject("tailscale");
            if (ts == null) throw new IllegalStateException("N1 未返回 Tailscale 状态");
            renderTailscale(ts);
            String loginUrl = ts.optString("login_url", "");
            if (ts.optBoolean("online")) {
                adminStatus.setText("Tailscale 已登录。");
            } else if (validTailscaleLogin(loginUrl)) {
                tailscaleLoginUrl = loginUrl;
                tsOpenLogin.setVisibility(View.VISIBLE);
                openBrowser(loginUrl, "请在浏览器中完成 Tailscale 登录");
                adminStatus.setText("一次性 Tailscale 登录链接已在浏览器打开。请由你本人完成登录。");
                lastAdminRefresh = 0;
            } else {
                adminStatus.setText("Tailscale 尚未返回登录入口，请稍后刷新状态重试。");
            }
            updateAdminButtons();
        });
    }

    private void openTailscaleLogin() {
        if (adminBusy || tailscaleLoginUrl.isEmpty()) return;
        if (!validTailscaleLogin(tailscaleLoginUrl)) {
            tailscaleLoginUrl = "";
            tsOpenLogin.setVisibility(View.GONE);
            Toast.makeText(this, "登录链接已失效，请重新生成", Toast.LENGTH_LONG).show();
            return;
        }
        openBrowser(tailscaleLoginUrl, "请在浏览器中完成 Tailscale 登录");
    }

    private void tailscaleServe() {
        if (adminBusy || !adminLoggedIn) return;
        beginAdminOperation("正在启用 Tailscale Serve（仅 Tailnet）…");
        String secret = currentControlToken();
        N1ApiClient client = apiForOperation();
        if (client == null) {
            adminBusy = false;
            updateAdminButtons();
            return;
        }
        runAsync(() -> {
            client.login(secret);
            return client.tailscaleServe();
        }, result -> {
            JSONObject ts = result.optJSONObject("tailscale");
            if (ts == null) throw new IllegalStateException("N1 未返回 Tailscale 状态");
            renderTailscale(ts);
            adminStatus.setText("Tailscale Serve 已启用，仅允许同一 Tailnet 内的设备访问。");
            updateAdminButtons();
        });
    }

    private void openServeAddress() {
        if (adminBusy || serveUrl.isEmpty()) return;
        openBrowser(serveUrl, "正在打开 N1 Tailscale 网页入口");
    }

    private static boolean validTailscaleLogin(String value) {
        try {
            URI uri = URI.create(value);
            String host = uri.getHost();
            return "https".equalsIgnoreCase(uri.getScheme()) && host != null &&
                (host.equals("tailscale.com") || host.endsWith(".tailscale.com"));
        } catch (Exception ignored) { return false; }
    }

    private void openBrowser(String value, String message) {
        try {
            URI uri = URI.create(value);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null) throw new Exception();
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(value)));
            Toast.makeText(this, message, Toast.LENGTH_LONG).show();
        } catch (Exception exc) {
            Toast.makeText(this, "无法打开浏览器，请检查链接和系统浏览器设置", Toast.LENGTH_LONG).show();
        }
    }

    private interface Task { JSONObject run() throws Exception; }
    private interface Success { void run(JSONObject result) throws Exception; }

    private void runAsync(Task task, Success success) {
        io.execute(() -> {
            try {
                JSONObject result = task.run();
                handler.post(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    adminBusy = false;
                    adminLoggedIn = true;
                    updateAdminButtons();
                    try { success.run(result); }
                    catch (Exception exc) {
                        adminBusy = false;
                        updateAdminButtons();
                        showAdminError(exc);
                    }
                });
            } catch (Exception exc) {
                handler.post(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    adminBusy = false;
                    if (exc instanceof N1ApiClient.ApiException && ((N1ApiClient.ApiException) exc).status == 401) adminLoggedIn = false;
                    updateAdminButtons();
                    showAdminError(exc);
                });
            }
        });
    }

    private void showAdminError(Exception exc) {
        String message;
        if (exc instanceof N1ApiClient.ApiException) message = exc.getMessage();
        else if (exc instanceof IOException) message = "无法连接 N1：" + exc.getMessage() + "。请检查 WSS 域名、Tailscale 和证书。";
        else if (exc instanceof IllegalArgumentException || exc instanceof IllegalStateException) message = exc.getMessage();
        else message = "N1 操作失败：" + (exc.getMessage() == null ? exc.getClass().getSimpleName() : exc.getMessage());
        adminStatus.setText(message);
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
    }

    @Override protected void onResume() {
        super.onResume();
        handler.post(refresh);
        if (!adminBusy && SystemClock.elapsedRealtime() - lastAdminRefresh > 3000 && currentControlToken().length() > 0) {
            handler.postDelayed(this::refreshAdmin, 300);
        }
    }

    @Override protected void onPause() {
        super.onPause();
        handler.removeCallbacks(refresh);
    }

    @Override protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        io.shutdownNow();
        super.onDestroy();
    }
}
