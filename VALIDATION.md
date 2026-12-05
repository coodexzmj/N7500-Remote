# 验证记录

验证日期：2026-12-05
发布版本：`0.2.3-n1`（安卓 APK `0.2.1-n1`）

本文件刻意区分“自动回归通过”“现场人工确认”和“尚未闭环”的验证范围。

## 本机自动回归

环境：

- Windows / Python 3.12.10
- Node.js 24.21.0
- 本机没有可用的 `javac`，因此本次未重新编译 Java 断言测试程序

结果：

```text
python -m unittest -v test_radio.py
Ran 40 tests in 6.338s
OK
```

覆盖内容包括：

- Gaia/Audio 协议分片、重组、转义和重同步。
- SBC 编解码、32 kHz PCM 和 mu-law 播放线路。
- 32/48 kHz 工作线程、自适应抖动缓冲、积压追赶和短突发。
- 快速监听者完整接收音频突发，慢监听者不阻塞其他监听者或录音。
- 鉴权、Origin、控制台私密录音和会话处理。
- 控制台密钥 6～32 位边界、自定义、持久化和当前会话保持。
- 信道隐藏/恢复、组合频率/功率/收发亚音写入、单次备份与逐项读回、功率/频率锁定和无 APRS 误切换。
- PTT 单一持有者、断线、静音超时和释放。
- Tailscale 登录/Serve API 的模拟状态；控制台密钥、发射许可与 Tailscale 管理入口集中在安卓 APK。

Node 工作线程与网页检查：

```text
PASS: 32/48kHz capture/playback, mu-law decoding, adaptive jitter buffer,
backlog catch-up, short bursts, receive diagnostics and UI syntax
```

Python 语法编译：

```text
python -m py_compile app.py audio.py protocol.py streaming.py tailscale_manager.py test_radio.py
OK
```

## 本次针对性修复

`Radio.queue_playback()` 已改为异步逐包发布，每发布一个 20 ms 音频包就让出一次事件循环。这样快速 WebSocket 监听者可以在解码大突发期间及时排空有界队列，不再等整段解码结束后才获得调度。

对应回归项：

```text
test_fast_listener_receives_whole_burst_without_scheduler_drops ... ok
test_slow_audio_listener_does_not_block_fast_listener_or_recording ... ok
```

## 现场已验证

来自项目使用者的现场反馈：

- 安卓网关、N1 网页和电台控制链路已成功联调。
- 网页 PTT / 实际发射曾由使用者手动测试并反馈通过。
- 使用不在本地 Wi-Fi 的 iPhone 通过远程网络完成过发射侧测试。

此记录只说明对应的现场步骤曾经成功，不等同于把所有硬件、网络和音频组合都标记为通过。

## 尚未闭环或未重跑

### N1 上的 Python 3.10 聚合突发

此前在 N1 Python 3.10 上运行三条音频专项测试时，两条通过，聚合突发测试失败，数量为 `28160 != 64000`。

本次已在 Python 3.12 的完整 40 项回归中通过；**尚未把新代码部署到 N1 后在 Python 3.10 重跑该专项测试**。

在完成 N1 实机重跑前，不应把 Python 3.10 大突发场景写成已通过。

### iPhone 端到端可听声音

此前远程 iPhone 测试曾出现：

- 网络显示已连接且有信号强度。
- “音频连接”反复跳动，“收到声音”始终为尚未收到，“播放进度”始终为尚未播放。
- 手机扬声器本身可正常播放声音。

后续自动测试覆盖了音频到达、队列、PCM/mu-law 解码和网页语法，但没有替代真实 iPhone 的最终人耳闭环。

发布前仍建议进行一次明确记录结果的实机复验：

1. 使用 Tailscale HTTPS 地址打开 N1。
2. 点击开始收听，确认页面显示收到音频和播放进度。
3. 由另一电台发射，确认 iPhone 扬声器真实听到声音。
4. 锁屏、切换网络、断线重连后再次重复。

在完成这一步前，本项目不宣称远程接收音频已在所有 iPhone 场景完成验收。

### Java 断言程序

仓库保留 `android/verification/TxGuardChecks.java`。此前环境中的一次运行报告 11 个断言通过，但本次发布环境没有 `javac`，所以没有把这次结果作为本次版本的新鲜验证。

### 安卓 APK

本仓库不提交 APK。需要用 JDK 17 和 Android SDK 35 从当前 `0.2.1-n1` APK 源码自行构建；按约定，全部网页迭代结束后统一重建 APK。未把任何旧测试 APK、调试签名包或本机专用包混入 Release。

## 发布结论

- **源码级自动回归：通过。**
- **PTT/发射现场人工测试：使用者的既有反馈为通过。**
- **N1 Python 3.10 大突发专项：待实机重跑。**
- **iPhone 远程接收人耳闭环：待最终复验。**
- **安卓 APK 当前源码构建：本次未执行，仓库不附二进制。**
