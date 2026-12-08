# 验证记录

验证日期：2026-12-08
发布版本：`0.3.1-n1`（服务端/网页 `0.3.1-n1`，安卓 APK `0.3.1-n1` / versionCode 9）

本文件刻意区分“自动回归通过”“现场人工确认”和“尚未闭环”的验证范围。

## 0.3.1 网关应用内管理服务端

```text
PASS: 真机 Android 7.1.2 / 1920x1080 — 「服务端（本机）」卡片渲染，状态灯显示 运行中 · 127.0.0.1:8081
PASS: 应用内启动服务端后，https://<tailnet>/ 恢复 200；网关重新连接：connected/ready = True/True
PASS: 开机自动启动服务端开关置为“开启”，偏好已持久化
PASS: Python 64 项 + Node 断言全过；APK versionCode 9 / versionName 0.3.1-n1（aapt 校验）
```

- 过程中修掉的自伤：状态探测写在主线程 → `NetworkOnMainThreadException` → 永远显示"未运行"；改为 `io` 线程探测 + 主线程刷新。
- 签名变化：本次 APK 与设备上旧版签名不同，安装需先卸载（清空应用内令牌，需重填一次）。
- 现场待确认：真正重启设备后，开机自启是否按顺序拉起（服务端 → 网关）。

## 0.3.0 发布整理

```text
PASS: dist/ 两个包 + SHA256SUMS；deploy/make-release.sh 可一键复现
PASS: docs/INSTALL.md、docs/FEATURES.md 完成；术语统一为“一台安卓设备”
```

## 0.2.42 – 0.2.46 网页与面板

```text
PASS: 全部页签可上下滚动；切页签回顶部；无 pageerror
PASS: 电码输入框/发射按钮可见；SSTV 卡在 APRS 页、电码参数卡在状态页
PASS: SSTV 选图端到端；Robot36 编码 36.4 s、Martin M1 117.9 s
PASS: SSTV 停止发射：帧数冻结、ptt_stop 已发、按钮复位
```

- 修复两处自身引入的回归：`let directGain` 声明误删导致初始化中断；区间切片删除带走整块 SSTV 引擎。均已补断言。

## 0.2.39 – 0.2.41 功能落地

```text
PASS: N1 真机 — 禁噪等级写入并回读；APRS 守候 ON/OFF 均回读通过
PASS: /leaflet.js /leaflet.css 自托管 200；高德瓦片渲染正常
```

- **已废弃**：0.2.41 的 VCClient 变声在 0.2.43 已被移除，不再验证。
- **固件事实**：`READ_STATUS` + power-status body 拿不到电池电压/电量。

## 长期未闭环项

| 项目 | 状态 |
| --- | --- |
| 断电重启后开机自启的实际表现 | 待现场确认 |
| iPhone 实机音量滑杆线性度 | 待现场确认 |
| SSTV 实收质量（弱信号噪点、首帧斜调） | 待现场确认 |
| APRS 实际报文接收（需守候在 144.640） | 待现场确认 |
| RF 频谱 | 不可行（固件无扫频接口） |
