package org.radio.n7500gateway;

import java.io.IOException;
import java.net.URI;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import okhttp3.Cookie;
import okhttp3.CookieJar;
import okhttp3.HttpUrl;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okhttp3.ResponseBody;
import org.json.JSONObject;

/** Minimal authenticated REST client for the existing N1 control APIs. */
final class N1ApiClient {
    static final class ApiException extends IOException {
        final int status;
        ApiException(int status, String message) { super(message); this.status = status; }
    }

    private static final MediaType JSON = MediaType.get("application/json; charset=utf-8");
    private final HttpUrl base;
    private final String origin;
    private final OkHttpClient client;
    private final Map<String, List<Cookie>> cookies = new ConcurrentHashMap<>();

    N1ApiClient(String gatewayUrl) {
        URI uri = parseGateway(gatewayUrl);
        boolean secure = "wss".equalsIgnoreCase(uri.getScheme());
        int defaultPort = secure ? 443 : 80;
        String host = uri.getHost();
        if (host == null) throw new IllegalArgumentException("服务器地址缺少主机名");
        String authority;
        if (host.contains(":") && !host.startsWith("[")) authority = "[" + host + "]";
        else authority = host;
        if (uri.getPort() != -1 && uri.getPort() != defaultPort) authority += ":" + uri.getPort();
        origin = (secure ? "https://" : "http://") + authority;
        base = HttpUrl.get(origin + "/");
        CookieJar jar = new CookieJar() {
            @Override public void saveFromResponse(HttpUrl url, List<Cookie> values) {
                synchronized (cookies) {
                    List<Cookie> stored = cookies.computeIfAbsent(url.host(), key -> new ArrayList<>());
                    for (Cookie value : values) {
                        stored.removeIf(old -> old.name().equals(value.name()) && old.path().equals(value.path()));
                        stored.add(value);
                    }
                }
            }
            @Override public List<Cookie> loadForRequest(HttpUrl url) {
                synchronized (cookies) {
                    List<Cookie> stored = cookies.get(url.host());
                    if (stored == null) return Collections.emptyList();
                    List<Cookie> result = new ArrayList<>();
                    for (Cookie cookie : stored) {
                        if (cookie.matches(url)) result.add(cookie);
                    }
                    return result;
                }
            }
        };
        client = new OkHttpClient.Builder()
            .cookieJar(jar)
            .followRedirects(false)
            .followSslRedirects(false)
            .connectTimeout(12, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(20, TimeUnit.SECONDS)
            .build();
    }

    static URI parseGateway(String value) {
        URI uri;
        try { uri = URI.create(value.trim()); }
        catch (Exception exc) { throw new IllegalArgumentException("服务器地址格式无效"); }
        boolean secure = "wss".equalsIgnoreCase(uri.getScheme());
        boolean localLoopback = "ws".equalsIgnoreCase(uri.getScheme())
                && "127.0.0.1".equals(uri.getHost())
                && uri.getPort() == 8081;
        if ((!secure && !localLoopback)
                || uri.getHost() == null
                || uri.getUserInfo() != null
                || uri.getQuery() != null
                || uri.getFragment() != null
                || !"/gateway".equals(uri.getPath())) {
            throw new IllegalArgumentException("服务器地址须为 wss://你的域名/gateway；N1 本机可使用 ws://127.0.0.1:8081/gateway");
        }
        return uri;
    }

    private HttpUrl endpoint(String path) {
        return base.newBuilder().encodedPath(path).build();
    }

    private JSONObject postJson(String path, JSONObject payload) throws IOException {
        RequestBody body = RequestBody.create(payload.toString(), JSON);
        return execute(new Request.Builder().url(endpoint(path)).post(body).build());
    }

    private JSONObject getJson(String path) throws IOException {
        return execute(new Request.Builder().url(endpoint(path)).get().build());
    }

    private JSONObject execute(Request request) throws IOException {
        Request signed = request.newBuilder()
            .header("Origin", origin)
            .header("Accept", "application/json")
            .header("Cache-Control", "no-store")
            .build();
        try (Response response = client.newCall(signed).execute();
             ResponseBody body = response.body()) {
            String text = body == null ? "" : body.string();
            if (!response.isSuccessful()) {
                String message = cleanError(text);
                if (message.isEmpty()) {
                    if (response.code() == 401) message = "N1 控制台密钥不正确或登录已过期";
                    else if (response.code() == 403) message = "N1 拒绝了请求来源，请检查服务器地址";
                    else if (response.code() == 429) message = "尝试次数过多，请稍后再试";
                    else message = "N1 请求失败（HTTP " + response.code() + "）";
                }
                throw new ApiException(response.code(), message);
            }
            if (text.trim().isEmpty()) return new JSONObject();
            try { return new JSONObject(text); }
            catch (Exception exc) { throw new IOException("N1 返回的数据格式无效"); }
        }
    }

    private static String cleanError(String body) {
        String text = body == null ? "" : body.trim();
        if (text.isEmpty()) return "";
        try {
            String message = new JSONObject(text).optString("error", "");
            if (!message.isEmpty()) text = message;
        } catch (Exception ignored) {}
        if (text.startsWith("<html") || text.startsWith("<!")) return "";
        text = text.replaceAll("\\s+", " ");
        return text.length() > 300 ? text.substring(0, 300) : text;
    }

    String sessionCookie() {
        synchronized (cookies) {
            for (List<Cookie> stored : cookies.values()) {
                for (Cookie cookie : stored) {
                    if ("session".equals(cookie.name())) return cookie.value();
                }
            }
        }
        return "";
    }

    JSONObject login(String controlToken) throws IOException {
        JSONObject body = new JSONObject();
        try { body.put("token", controlToken); }
        catch (Exception exc) { throw new IOException("登录请求无效"); }
        return postJson("/login", body);
    }

    JSONObject system() throws IOException { return getJson("/api/system"); }

    JSONObject updateControlToken(String token) throws IOException {
        JSONObject body = new JSONObject();
        try { body.put("token", token).put("confirm", true); }
        catch (Exception exc) { throw new IOException("密钥请求无效"); }
        return postJson("/api/settings/control-token", body);
    }

    JSONObject updateTx(boolean enabled) throws IOException {
        JSONObject body = new JSONObject();
        try { body.put("enabled", enabled); if (enabled) body.put("confirm", true); }
        catch (Exception exc) { throw new IOException("发射设置请求无效"); }
        return postJson("/api/settings/tx", body);
    }

    JSONObject tailscaleLogin() throws IOException { return postJson("/api/tailscale/login", new JSONObject()); }

    JSONObject tailscaleServe() throws IOException { return postJson("/api/tailscale/serve", new JSONObject()); }
}
