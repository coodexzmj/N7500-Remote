# 验证记录

验证日期：2026-12-08
发布版本：`0.3.0-n1`（服务端/网页 `0.3.0-n1`，安卓 APK `0.3.0-n1` / versionCode 8）

本文件刻意区分“自动回归通过”“现场人工确认”和“尚未闭环”的验证范围。历史版本只保留仍然有效的结论，已被后续版本推翻的明确标注为“已废弃”。

## 0.3.0 发布整理

```text
PASS: 64 Python tests (test_radio) + 11 (test_signal_monitor)
PASS: Node checks (test_worklet) 全过，含 SSTV 引擎存在性、停止按钮、面板归属断言
PASS: APK 从源码构建：build-tools 35 / platform 35，versionCode 8，调试证书签名
PASS: deploy/make-release.sh 产出 dist/ 两个包 + SHA256SUMS.txt，校验一致
PASS: docs/INSTALL.md、docs/FEATURES.md 完成并从 README 链接
```

- APK 构建环境：JDK 17 + Android SDK（cmdline-tools 装到 `C:\Android`，`android/local.properties` 写 `sdk.dir=C:/Android`）。
- 调试签名可覆盖旧版安装；若日后换签名需先卸载（会清掉网关令牌）。
- 现场待确认：新 APK 覆盖安装后网关配对是否保持；`docs/INSTALL.md` 在干净设备上可完整复现。

## 0.2.42 – 0.2.46 网页与面板

```text
PASS: 全部页签可上下滚动（控制 1417px / APRS 1733px / 状态 3600px 均超一屏且可滚），切页签回顶部
PASS: 电码模式输入框与「发射电码」按钮可见；SSTV 卡属 APRS 页、电码参数卡属状态页
PASS: SSTV 选图端到端（缩略图 / 文件名提示 / 消息），Robot36 编码 36.4 s、Martin M1 117.9 s
PASS: SSTV 停止发射：模拟 ws 下 1.2 s 发 51 帧 → 停止后帧数冻结、ptt_stop 已发、按钮复位
```

- 期间修复两个自身引入的回归：`let directGain` 声明被误删导致初始化中断（音量、电码滑杆、APRS 开关、SSTV 选图全部静默失效）；区间切片删除把整块 SSTV 引擎带走（表现为 `Can't find variable: sstvState`）。两者均已补断言防复发。

## 0.2.39 – 0.2.41 功能落地

```text
PASS: N1 真机 — 禁噪等级写入并回读（固件全机一个值，两路同步）
PASS: N1 真机 — APRS 守候 ON 写 144.640 到 B 路、OFF 恢复原信道，均回读通过
PASS: /leaflet.js /leaflet.css 自托管 200；Playwright 在线确认高德瓦片渲染
```

- **已废弃**：0.2.41 曾接入 VCClient 变声（`/test` 往返 + worklet `txbypass`），0.2.43 已整体移除，不再验证。
- **固件事实**：`READ_STATUS` + power-status body 四种编码探测全部回普通 StatusExt，**拿不到电池电压/电量**，电压显示已回退。

## 0.2.36 – 0.2.37

```text
PASS: 接收音量滑杆（iOS 直连增益 / Worklet 系数，localStorage 记忆）
PASS: 单文件模拟器 simulator.html 零外部依赖；/demo、/simulator.html 线上 200
```

## 长期未闭环项

| 项目 | 状态 |
| --- | --- |
| iPhone 实机拖动音量滑杆的线性度（含蓝牙耳机） | 待现场确认 |
| SSTV 实收质量（弱信号噪点、首帧斜调） | 待现场确认 |
| APRS 实际报文接收（需守候信道在 144.640） | 待现场确认 |
| 频谱功能 | RF 不可行（无扫频接口）；音频频谱未实现 |
| 录音转写（Whisper） | 默认关闭，需额外模型 |
