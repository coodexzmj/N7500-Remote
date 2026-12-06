package org.radio.n7500gateway;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/** Full-screen N1 local console using the existing authenticated web endpoints. */
public class LocalConsoleActivity extends Activity {
    static final String CONTROL_TOKEN = "control_token";

    private static final String LOCAL_PAGE = "http://127.0.0.1:8081/local-webview";
    private static final String LOCAL_ORIGIN = "http://127.0.0.1:8081";
    private static final int RECORD_AUDIO_REQUEST = 7500;

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final AtomicBoolean finished = new AtomicBoolean(false);
    private LinearLayout root;
    private TextView loading;
    private ProgressBar progress;
    private WebView webView;
    private String sessionCookie = "";
    private boolean pageStarted;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(24, 30, 24, 24);
        root.setBackgroundColor(Color.WHITE);
        setContentView(root);

        loading = new TextView(this);
        loading.setTextColor(Color.rgb(60, 60, 67));
        loading.setTextSize(17);
        loading.setText("正在连接 N1 本机网页服务…");
        root.addView(loading, new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        progress = new ProgressBar(this);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        progressParams.setMargins(0, 22, 0, 0);
        root.addView(progress, progressParams);

        String token = getIntent().getStringExtra(CONTROL_TOKEN);
        if (token == null || token.trim().length() < 6 || token.trim().length() > 32) {
            showFatal("控制台访问密钥无效，请返回 APK 主页面重新输入。");
            return;
        }
        prepareSessionAndLoad(token.trim());
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, RECORD_AUDIO_REQUEST);
        }
    }

    private void prepareSessionAndLoad(String token) {
        loading.setText("正在登录 N1 本机服务…");
        io.execute(() -> {
            try {
                N1ApiClient client = new N1ApiClient("ws://127.0.0.1:8081/gateway");
                client.login(token);
                String session = client.sessionCookie();
                if (session.isEmpty()) throw new IllegalStateException("N1 未返回登录会话");
                runOnUiThread(() -> {
                    if (finished.get()) return;
                    sessionCookie = session;
                    applyCookieAndLoad();
                });
            } catch (Exception exc) {
                runOnUiThread(() -> {
                    if (finished.get()) return;
                    showFatal(readableError(exc));
                });
            }
        });
    }

    private static String readableError(Exception exc) {
        String detail = exc.getMessage();
        if (detail == null || detail.trim().isEmpty()) detail = exc.getClass().getSimpleName();
        if (exc instanceof java.io.IOException) {
            return "无法连接 N1 本机网页服务。\n\n请确认 N1 服务端已启动并监听 127.0.0.1:8081。\n\n" + detail;
        }
        return "N1 本机页面登录失败。\n\n" + detail;
    }

    private void applyCookieAndLoad() {
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setCookie(LOCAL_ORIGIN, "session=" + sessionCookie + "; Path=/");
        cookies.flush();
        loading.setText("正在载入 N1 本机操作页面…");
        webView = new WebView(this);
        webView.setBackgroundColor(Color.WHITE);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        webView.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest request) {
                Uri origin = request.getOrigin();
                boolean local = "127.0.0.1".equals(origin.getHost()) && origin.getPort() == 8081;
                boolean wantsAudio = request.getResources().length > 0;
                for (String resource : request.getResources()) {
                    if (!PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resource)) wantsAudio = false;
                }
                if (local && wantsAudio
                        && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                } else {
                    request.deny();
                }
            }
        });
        webView.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, String url) {
                if (url != null && url.startsWith("n7500://open-full")) {
                    startActivity(new Intent(LocalConsoleActivity.this, MainActivity.class));
                    finish();
                    return true;
                }
                return false;
            }

            @Override public void onPageFinished(WebView view, String url) {
                if (finished.get()) return;
                pageStarted = true;
                loading.setVisibility(android.view.View.GONE);
                progress.setVisibility(android.view.View.GONE);
                if (webView != null && webView.getParent() == null) {
                    root.removeAllViews();
                    root.setPadding(0, 0, 0, 0);
                    root.addView(webView, new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                }
            }
        });
        webView.loadUrl(LOCAL_PAGE);
    }

    private void showFatal(String message) {
        if (finished.get()) return;
        loading.setText(message);
        progress.setVisibility(android.view.View.GONE);
        new AlertDialog.Builder(this)
            .setTitle("无法打开 N1 本机页面")
            .setMessage(message)
            .setPositiveButton("返回 APK", (dialog, which) -> finish())
            .setCancelable(false)
            .show();
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code != RECORD_AUDIO_REQUEST) return;
        // The console remains usable for receive/status even when microphone
        // permission is declined. PTT will stay unavailable until permission
        // is granted from Android settings.
        if (grants.length == 0 || grants[0] != PackageManager.PERMISSION_GRANTED) {
            android.widget.Toast.makeText(this,
                "麦克风权限未授权；仍可打开操控台收听和查看状态，但 PTT 不可用。",
                android.widget.Toast.LENGTH_LONG).show();
        }
    }

    @Override public void onBackPressed() {
        if (webView != null && webView.canGoBack()) webView.goBack();
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        finished.set(true);
        io.shutdownNow();
        if (webView != null) {
            webView.stopLoading();
            webView.setWebChromeClient(null);
            webView.setWebViewClient(null);
            webView.destroy();
            webView = null;
        }
        if (!sessionCookie.isEmpty()) {
            CookieManager cookies = CookieManager.getInstance();
            cookies.setCookie(LOCAL_ORIGIN, "session=; Path=/; Max-Age=0");
            cookies.flush();
            sessionCookie = "";
        }
        super.onDestroy();
    }
}
