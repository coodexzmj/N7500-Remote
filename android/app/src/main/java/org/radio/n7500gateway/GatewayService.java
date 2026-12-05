package org.radio.n7500gateway;

import android.app.*;
import android.bluetooth.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.os.*;
import org.json.JSONObject;
import okhttp3.*;
import okio.ByteString;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

public class GatewayService extends Service {
    public static volatile String status = "网关未启动";
    public static volatile boolean running;
    private static final UUID CONTROL = UUID.fromString("00001101-0000-1000-8000-00805f9b34fb");
    private static final UUID AUDIO = UUID.fromString("39144315-32fa-40db-85ed-fbfeba2d86e6");
    private static final byte[] END = {0x7e,1,0,0,0,0,0,0,0,0,0x7e};
    private final Object audioLock = new Object();
    private volatile BluetoothSocket control, audio;
    private volatile WebSocket ws;
    private volatile boolean stopping;
    private final TxGuard txGuard = new TxGuard();
    private volatile CountDownLatch done;
    private Thread worker;
    private ScheduledExecutorService timer;
    private PowerManager.WakeLock wake;
    private OkHttpClient client;

    @Override public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager.class).createNotificationChannel(new NotificationChannel("gateway", "N7500 蓝牙网关", NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent open = PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
            ? new Notification.Builder(this,"gateway")
            : new Notification.Builder(this);
        Notification n = builder.setSmallIcon(android.R.drawable.stat_sys_data_bluetooth).setContentTitle("N7500 远程网关").setContentText("正在保持电台与服务器连接").setContentIntent(open).setOngoing(true).build();
        if (Build.VERSION.SDK_INT >= 29) startForeground(1,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE); else startForeground(1,n);
        wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"n7500:gateway"); wake.acquire(12*60*60*1000L);
        client = new OkHttpClient.Builder().pingInterval(5,TimeUnit.SECONDS).connectTimeout(15,TimeUnit.SECONDS).readTimeout(0,TimeUnit.MILLISECONDS).build();
        timer = Executors.newScheduledThreadPool(2);
        timer.scheduleWithFixedDelay(() -> {
            long now = SystemClock.elapsedRealtime();
            if (txGuard.expired(now)) {
                releasePtt(); sendJson("{\"type\":\"watchdog\"}"); status="PTT 看门狗已释放发射";
            }
            if (wake!=null && !wake.isHeld() && !stopping) wake.acquire(12*60*60*1000L);
        },100,100,TimeUnit.MILLISECONDS);
    }
    @Override public int onStartCommand(Intent i,int flags,int id) {
        if (worker==null) { running=true; worker=new Thread(this::runLoop,"n7500-gateway"); worker.start(); }
        return START_NOT_STICKY;
    }
    @SuppressWarnings("MissingPermission") private BluetoothSocket connect(BluetoothDevice d,UUID uuid) throws IOException {
        BluetoothSocket s=d.createRfcommSocketToServiceRecord(uuid);
        if (uuid.equals(CONTROL)) control=s; else audio=s;
        timer.schedule(() -> { if (!s.isConnected()) close(s); },20,TimeUnit.SECONDS);
        s.connect(); return s;
    }
    @SuppressWarnings("MissingPermission") private void runLoop() {
        int delay=3;
        while (!stopping) {
            done=new CountDownLatch(1);
            try {
                var prefs=getSharedPreferences("gateway",0);
                BluetoothAdapter adapter=getSystemService(BluetoothManager.class).getAdapter();
                if (adapter==null || !adapter.isEnabled()) throw new IOException("请开启蓝牙");
                BluetoothDevice device=adapter.getRemoteDevice(prefs.getString("device",""));
                status="正在连接 N7500 控制通道…"; connect(device,CONTROL);
                status="正在连接 N7500 音频通道…"; connect(device,AUDIO);
                releasePtt();
                status="蓝牙已连接，正在连接服务器…";
                Request request=new Request.Builder().url(prefs.getString("url","")).header("Authorization","Bearer "+SecurePrefs.token(this)).build();
                ws=client.newWebSocket(request,new WebSocketListener() {
                    @Override public void onOpen(WebSocket socket,Response response) {
                        ws=socket; status="蓝牙与服务器已连接 · 等待网页控制";
                        socket.send("{\"type\":\"ready\",\"protocol\":1}");
                        readSocket(control,1,socket); readSocket(audio,2,socket);
                    }
                    @Override public void onMessage(WebSocket socket,String text) {
                        if (socket!=ws || stopping) return;
                        try {
                            String type=new JSONObject(text).optString("type"); long now=SystemClock.elapsedRealtime();
                            switch(type) {
                                case "arm": txGuard.arm(now); socket.send("{\"type\":\"armed\"}"); break;
                                case "lease": txGuard.lease(now); break;
                                case "disarm": releasePtt(); break;
                            }
                        } catch(Exception e) { fail("服务器控制消息无效"); }
                    }
                    @Override public void onMessage(WebSocket socket,ByteString bytes) {
                        if (socket!=ws || stopping || bytes.size()<2 || bytes.size()>65536) return;
                        byte[] b=bytes.toByteArray();
                        try {
                            if (b[0]==1) { synchronized(control) { control.getOutputStream().write(b,1,b.length-1); } }
                            else if (b[0]==2) {
                                long now=SystemClock.elapsedRealtime();
                                if (!txGuard.canSend(now)) return;
                                synchronized(audioLock) { audio.getOutputStream().write(b,1,b.length-1); }
                            }
                        } catch(Exception e) { fail("蓝牙写入失败"); }
                    }
                    @Override public void onFailure(WebSocket socket,Throwable e,Response response) { if(socket==ws) fail(response!=null ? "服务器拒绝连接 HTTP "+response.code() : "服务器连接中断，检查域名、证书和网络"); }
                    @Override public void onClosed(WebSocket socket,int c,String r) { if(socket==ws) fail("服务器已断开"); }
                    @Override public void onClosing(WebSocket socket,int c,String r) { if(socket==ws) fail("服务器正在断开"); socket.close(c,null); }
                });
                done.await(); delay=3;
            } catch(Exception e) { if(!stopping) status="连接失败："+e.getClass().getSimpleName()+"。请检查蓝牙配对、HT 占用和配置；即将重试。"; }
            finally { releasePtt(); WebSocket old=ws; ws=null; if(old!=null) old.cancel(); close(control); close(audio); control=null; audio=null; }
            if (!stopping) { try { Thread.sleep(delay*1000L); } catch(InterruptedException ignored) {} delay=Math.min(30,delay*2); }
        }
    }
    private void readSocket(BluetoothSocket socket,int channel,WebSocket connection) {
        new Thread(() -> {
            try {
                byte[] buf=new byte[4097]; buf[0]=(byte)channel;
                InputStream input=socket.getInputStream();
                while(!stopping && ws==connection) {
                    int n=input.read(buf,1,4096); if(n<0) throw new EOFException();
                    if(connection.queueSize()>256*1024 || !connection.send(ByteString.of(buf,0,n+1))) throw new IOException("network congestion");
                }
            } catch(Exception e) { if(ws==connection) fail("蓝牙或网络中断，正在重连"); }
        },"n7500-rx-"+channel).start();
    }
    private void sendJson(String s) { WebSocket w=ws; if(w!=null) w.send(s); }
    private void fail(String message) { status=message; releasePtt(); CountDownLatch d=done; if(d!=null) d.countDown(); }
    private void releasePtt() {
        txGuard.release();
        BluetoothSocket a=audio;
        if(a!=null && a.isConnected()) {
            if(timer==null || timer.isShutdown()) { close(a); return; }
            // A blocked RFCOMM write must not prevent teardown forever.
            java.util.concurrent.atomic.AtomicBoolean finished = new java.util.concurrent.atomic.AtomicBoolean(false);
            timer.schedule(() -> { if(!finished.get()) close(a); },500,TimeUnit.MILLISECONDS);
            try { synchronized(audioLock) { a.getOutputStream().write(END); a.getOutputStream().write(END); } } catch(Exception ignored) { close(a); }
            finally { finished.set(true); }
        }
    }
    private static void close(BluetoothSocket s) { if(s!=null) try { s.close(); } catch(Exception ignored) {} }
    @Override public void onDestroy() {
        stopping=true; running=false;
        releasePtt(); if(done!=null) done.countDown(); if(ws!=null) ws.cancel(); close(control); close(audio);
        if(worker!=null) worker.interrupt(); if(timer!=null) timer.shutdownNow();
        if(wake!=null && wake.isHeld()) wake.release(); if(client!=null) client.dispatcher().executorService().shutdown();
        status="网关已停止 · 已请求释放 PTT"; super.onDestroy();
    }
    @Override public IBinder onBind(Intent i) { return null; }
}
