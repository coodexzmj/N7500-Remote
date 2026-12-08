# 验证记录

验证日期：2026-12-08
发布版本：`0.2.41-n1`（服务端/网页 `0.2.41-n1`，安卓 APK `0.2.5-n1` / versionCode 7）

本文件刻意区分“自动回归通过”“现场人工确认”和“尚未闭环”的验证范围。

## 0.2.41 VCClient 变声 / SSTV 收发 / 本地预设移除

```text
PASS: 64 Python tests + 11 signaling + Node checks (voice assertions rewritten for VCClient)
PASS: deployed 0.2.41-n1; live page carries sstvInline/vcUrl/sstvRxCard and no natural-voice reference
PASS: worklet txbypass path unit-verified via script syntax + integration page render
```

- **VCClient 变声**：状态页新增 VCClient 卡（地址/采样率/启用/测试）。工作流：PTT 时 worklet 以 `txbypass` 上行裸 16 kHz PCM → 页面按 80 ms 批量 POST `/test`（base64 int16）→ 回传音频双向重采样 → 以 16 kHz PCM 帧回注上行。失败自动回退原声，连续 25 次失败自动停用。**需要 VCClient 端允许跨域**；测试按钮报告具体失败原因。
- **本地预设移除**：TD-PSOLA 引擎、12 个预设、natural-voice.js 引用全部删除（node 断言改为“必须不出现”）。
- **SSTV 发射**：第 4 个发射模式；相册选图 → 居中裁剪到模式分辨率 → VIS 头 + Robot36/Martin M1/M2/Scottie 1/2 编码 → 32 kHz PCM 流式发射。PTT 上限 60→200 秒。
- **SSTV 接收**：状态页新增接收卡：检测 1900/1200 引导序列与 VIS 头（含偶校验），缓冲整幅音频后按模式时序逐线解码到画布；支持同 5 种模式。质量定位为业余级（零交叉鉴频）。
- 现场待确认：VCClient 实机转换（需在 PC 启动 VCClient 并加载 RVC 模型）；SSTV 实际收发对齐（首次使用可能有斜调，用同步脉冲自动纠正）。

## 0.2.40 地图修复 / APRS 守候开关 / 摩尔斯发射 / 页签去遮挡

```text
PASS: 64 Python tests + 11 signaling + Node checks (new assertions)
PASS: N1 hardware: APRS watch ON -> B slot 144.640 (empty channel programmed, backed up first),
      OFF -> previous B watch (channel 0) restored; both with readback verification
PASS: /leaflet.js /leaflet.css served from N1 (200); Playwright on live /demo: Amap tiles render
PASS: one-screen still holds; tab bar now scrolls with the page (nothing can be covered)
```

- 地图：Leaflet 自托管（unpkg 国内不可靠是根因）+ 高德栅格瓦片（GCJ-02，对 APRS 定位有约数百米偏移，可接受）+ circleMarker。
- APRS 守候：B 路写 144.640；空信道自动编程（写入前 `backups/` 备份原信道数据）；关闭恢复原 B 路。免占用策略见 CHANGELOG。
- 摩尔斯发射：头尾各 400 ms 静音；32 kHz s16 PCM 1280 字节/20 ms 帧经控制通道发送；55 秒上限；音高/速度滑杆在状态页（localStorage 持久化，试听同参数）。
- 设备电压：固件不支持（READ_STATUS+power body 4 种编码探测全部回普通 StatusExt），已回退。
- **设备信息可反显清单**（后续可做状态页“设备信息”卡）：固件/硬件版本（DevInfo.soft_ver/hw_ver）、厂商与产品 ID、信道容量、地区数、频段数、能力位（双 VFO/中功率/降噪/NOAA/GMRS）、实时 RSSI、收发状态、静噪开合、当前信道、双守/VFO/禁噪等级/扫描位。**不支持**：电池电压电量、温度、电台自身 GPS。
- 现场待确认：真机拖动禁噪滑杆与电码发射的实际听感（开头是否完整）。

## 0.2.39 禁噪等级 / 电压结论 / APRS 地图 / 微信式发射模式

```text
PASS: 64 Python tests (test_radio) + 11 (test_signal_monitor), Node checks
PASS: N1 hardware: {type:'squelch'} write+readback ok (current level 1); battery probe removed
PASS: Playwright: squelch sliders sync on both lines, mode button cycles 语音→文字→电码→语音
PASS: deployed 0.2.39-n1, gateway connected/ready
```

- 禁噪等级：固件 settings 字节 1 低 4 位为**全机共用** squelch_level；两路线路各放滑杆，写同一值（`{type:'squelch'}`，无 channel id，已在指令白名单豁免）。真机回读验证通过。
- 设备电压：**固件不支持**——READ_STATUS + power-status body 用 4 种编码探测（16bit/8bit、type 2/4），全部只回普通 StatusExt（`88 03 00 00`）。已移除电压行与轮询，避免无效流量。换支持该命令的固件后可按 `deploy` 历史里的探测代码恢复。
- APRS 地图：面板顶部 Leaflet/OSM 地图，标注带位置报文；识别为空的主因是**守候信道不在标注频率**（当前 145.1/145.775/144.775，标注 144.640），提示语直接写明。
- 发射模式：PTT 行改为 [模式切换 | 按住讲话/文字框 | 变声或发送]；文字/电码为占位（按发送提示“即将开放”）。
- 频谱：RF 频谱不可行（固件无扫频接口，只有当前信道 RSSI）；音频频谱可行（AnalyserNode FFT），待确认后再做。
- 现场待确认：真机拖动禁噪滑杆电台行为（0=常开？）与期望一致；APRS 地图在收到位置报文后标注正确。

## 0.2.37 接收音量 + 可分享演示页

```text
PASS: 64 Python tests (test_radio) + 11 (test_signal_monitor)
PASS: Node checks (volume slider, directGain path, Number(null) guard, demo wiring)
PASS: Playwright: volume 100 -> set 60 -> localStorage '60' -> survives reload; one-screen still holds 390/375/360
PASS: deployed 0.2.37-n1; /demo, /demo-mock.js, /simulator.html all HTTP 200 over Tailscale
PASS: live /demo opened in Chromium: auto-connects, title [演示], 4 channels, 3 fake recordings, volume 100%
```

- iOS 音量链路实测：iPhone 走 `scheduleDirectRx()` 逐包 `AudioBufferSourceNode` 直连 destination，**无增益节点**；Worklet 路径在 Apple 设备上增益恒 0（防双路重复播放）。原软件音量只有“静音”开关。
- 音量模块：控制页底部 0–100% 滑杆，`directGain`（iOS）与 Worklet 系数共用一个值，静音走同一函数，localStorage 记忆；修复 `Number(null)=0` 导致首次打开音量为 0 的缺陷。
- 单文件模拟器 `server/static/simulator.html`（222 KB）由 `deploy/build-demo.py` 生成：内联 demo mock、音频 Worklet（blob）与自然语音引擎，零外部依赖，可发给任何人在浏览器打开。
- 演示页不触碰真实电台：mock 响应全部指令，音频为合成提示音；访问者按 PTT 需浏览器麦克风权限，但音频不会发给任何真实设备。
- 现场待确认：iPhone 实机拖动音量滑杆是否线性有效（含蓝牙耳机）；访客打开模拟器的完整体验。

## 0.2.36 标题栏、信道名、录音筛选、地区分组、发射线路语义

```text
PASS: 64 Python tests (test_radio) + 11 (test_signal_monitor)
PASS: Node page checks (region field, name budget, IME guard, recording filter, no paging, bar plinth)
PASS: Playwright 390x844 render: optgroups 家里/公司, name clamp 6 chars -> 5 chars (10/10 字节), filter 4 -> 2 rows
PASS: N1 live: region write ok and persisted in data/channel_regions.json; snapshot exposes regions at root
PASS: deployed 0.2.36-n1, gateway connected/ready, tailscale online
```

- 名称：固件 GB18030 固定 10 字节（=5 汉字或 10 ASCII），页面实时显示字节预算并截断；`isComposing` 期间不截断，避免打断中文输入法。
- 录音：去掉下拉加载提示，一次渲染全部（保留上限 200 条）；标题右侧新增信道筛选。
- APRS：确认 `monitor.frequency=144.640`、`enabled=true`、`available=true`；该值只是**频率标注**，识别的是当前接收音频，电台不会自动调到 144.640（文案已改，原“监听频率”有误导）。
- 地区：存 N1 侧 `data/channel_regions.json`，不写电台；信道上“改了即存”。
- “修改信道并切换”：已改为切到**当前发射线路**的槽位（双守 B 时写 B 槽），另一槽与 `selected_vfo` 不动；原实现固定写 A 槽。
- 现场待确认：手机滚动时标签栏是否还透字；中文/英文/数字混输是否顺手；录音筛选切换是否即时。

## 0.2.35 录音列表不再阻塞音频 + 保留策略

```text
BEFORE: GET /recordings TTFB 2.41-2.44s ; small request during scan 1.55s
AFTER : GET /recordings TTFB 0.094-0.124s ; small request during fetch 0.107s
PASS  : prune removed 2546 wav, kept 174 files / 99.9 MB (limit 200 files / 100 MB)
PASS  : /recordings returns 138 items / 99.1 MB, newest 20261208T045456
PASS  : 63 Python tests (test_radio) + 11 (test_signal_monitor), Node checks
PASS  : deployed via deploy/n1-update.ps1, gateway connected/ready, tailscale online
```

- 根因：`Recorder.files()` 在事件循环里遍历 2719 个 wav 并逐个开 WAV 读时长；页面每段接收/每次 PTT 结束都会刷新。
- 修复：时长/来源按「name+mtime+size」缓存 + 1 秒 TTL（录音关闭即失效）、扫描改 `asyncio.to_thread`、页面仅在录音页可见时刷新。
- 保留策略：`Recorder(max_files=200, quota_bytes=100MB)`，启动与每次新建录音前裁剪，同步删除 `.json`。
- 首次升级一次性删除 2546 个旧录音（862 MB → 102 MB 目录占用）。备份里不含录音文件，删除不可恢复，这是按用户明确要求执行的。
- 现场待确认：连续对讲两句之间是否还有停顿；录音页翻看是否即时。

## 0.2.34 上行降带宽（F）

```text
PASS: 60 Python regression tests (test_radio) + 11 (test_signal_monitor)
PASS: Node worklet checks: 16 kHz capture, 320-byte mu-law packets, G.711 tolerance
PASS: N1 in-box check: uplink_pcm(320B) -> 1280 bytes / 640 samples @32 kHz, legacy 1280 B passthrough
PASS: deploy/n1-update.ps1 deployed 0.2.34-n1 over Tailscale; gateway connected/ready; tailscale online
PASS: served page references pcm-worklet.js?v=20261208-audio10
```

- 上行流量：64 kB/s（32 kHz PCM）→ **16 kB/s**（16 kHz mu-law），发射时与接收争带宽的问题从源头减半到四分之一。
- 录音仍按 32 kHz 存档（服务端升采样后同时送 SBC 与录音），与旧录音格式一致。
- 页面拥塞阈值随码率下调：跳帧 12 KB（≈0.75 s）、结束 24 KB 且连续 3 包。
- 现场待确认：真实对讲的语音清晰度与变声音色（16 kHz 上限会裁掉 8 kHz 以上频段），以及弱网下接收是否还出现 `audio subscriber failed`。
- 部署后网关未再出现 0.2.33 时的进程消失问题（connected/ready 立即可用）。

## 0.2.33 PTT 防误断（A + B）

```text
PASS: 59 Python regression tests (test_radio) + 11 (test_signal_monitor)
PASS: Node page/worklet checks (congestion policy, ptt_end handling)
PASS: deploy/n1-update.ps1 deployed 0.2.33-n1 over Tailscale with hash verification
PASS: N1 /api/system reports 0.2.33-n1; gateway connected/ready; Tailscale online; ptt_active=false
```

- 变更：网页拥塞阈值 16 KB→32 KB 跳帧 / 64 KB 连续 3 包才结束；服务端 lease 独立成 250 ms 任务；每条自动释放路径写 `PTT released: <原因>` 并给网页发 `ptt_end`。
- **部署过程异常（需记录）：**0.2.33 覆盖并重启网页服务后，安卓网关进程消失且无法自行恢复（`dumpsys` 里 ServiceRecord 指向已死亡的 pid；`am startservice`/`am start` 直接调用无效）。用 `su 0 /system/bin/runcon u:r:shell:s0 /system/bin/am ...` 才被接受，但应用启动后进程仍不驻留，最终重启 N1 恢复：网关 connected/ready、Tailscale online、`ptt_active=false`。DO（网页）与 APK 均未改动，重启后版本仍为 `0.2.33-n1`。
- 现场待确认：按住 PTT 是否还断；若断，页面现在会显示具体原因（“发射已结束：<原因>”），`server.log` 同时有 `PTT released: <原因>`。

## 0.2.32 控制页单屏、APRS 精简、远程更新通道

```text
PASS: 57 Python regression tests (test_radio)
PASS: 11 Python regression tests (test_signal_monitor)
PASS: Node worklet/page checks (no A/B cards on APRS, no page scroll, folded pills)
PASS: Playwright 390x844 / 375x667 / 360x640: document scrollHeight == viewport, no clipping
PASS: deploy/n1-update.ps1 deployed 0.2.32-n1 over Tailscale adb with hash verification
PASS: N1 /api/system reports 0.2.32-n1; gateway connected/ready; Tailscale online; ptt_active=false
```

- 远程更新脚本在真实远程路径上完成了一次完整部署：备份 `pre-0.2.32-n1-20261207-231242`，13 个文件逐一 SHA-256 比对一致，只重启网页服务，回读版本与源码一致；网关在重启后约 10 秒恢复 connected/ready（脚本已加入最多 6 次 × 4 秒的等待）。
- `setprop persist.adb.tcp.port 5555` 已执行，重启后 adbd 仍监听 5555；下次重启后应复核 `getprop persist.adb.tcp.port` 与 `adb connect n7500-n1:5555`。
- 现场待确认：真实手机上控制页是否一屏显示（本次用 Playwright 三档视口模拟）、APRS 页信息是否够用。

## 0.2.31 发射台并入 Live Radio

```text
PASS: 57 Python regression tests (test_radio)
PASS: 11 Python regression tests (test_signal_monitor)
PASS: Node worklet/page checks (merged console, line pickers, red TX state, hidden tools)
PASS: headless Chrome 500px idle + transmitting and 1280px desktop rendering
PASS: N1 /api/system reports 0.2.31-n1; gateway connected and ready; Tailscale online
PASS: served page contains the merged transmit block and no 远程讲话 / 准备发射
```

- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.31-n1-20261207-225133`；只覆盖 `app.py`、`static/index.html` 并只重启网页服务。
- 部署后 SHA-256：`app.py` `DF589ECD2F329632C4ABA636CE4B9217C17C0378704C78082D56F39184A9DBA6`；`static/index.html` `3EB85344FB8CC902E2A0CFE0EA6A24D185FE73B38821D70558DEF56E9F1591A5`。
- 渲染检查覆盖：手机宽度下 A/B 卡片右上角单选、PTT 与变声选择位于卡片内、发射时该线路卡片整体变红；桌面宽度下左信道右发射两列。
- 现场待确认：真机按住 PTT 时红框出现与松开的恢复、单守下点选另一线路的切换手感。

## 0.2.30 修掉“后一段语音前半段快进”

```text
PASS: 57 Python regression tests (test_radio)
PASS: 11 Python regression tests (test_signal_monitor)
PASS: Node worklet/page checks, including the back-to-back transmission case
PASS: N1 /api/system reports 0.2.30-n1; gateway connected and ready; Tailscale online
PASS: N1 served page references pcm-worklet.js?v=20261208-audio9 and flushDirectBacklog
PASS: deployed file SHA-256 matches the source tree
```

- 定位：播放端 `catchUp` 在队列超过 180 ms 时一次裁到 80 ms，丢弃的是队列头部，也就是紧接的下一段语音开头；段边界新包成批到达，因此每次都发生在第二段最前。
- 录音不是原因：录音与播放拿的是同一份解码 PCM，录音直接写 WAV、不经过播放缓冲；回放 N1 录音即可对照。
- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.30-n1-20261207-222428`；只覆盖 `app.py`、`static/index.html`、`static/pcm-worklet.js` 并只重启网页服务。
- 部署后 SHA-256：`app.py` `2039783C5D006F173451D049AAB9E180EF8D171F3218F0543B6E456DDCD1DBF6`；`static/index.html` `9EDF59C4D215E3CC15C7ACDE1AA5C16988461120CA61D81B90494D4FC4DD82E3`；`static/pcm-worklet.js` `530D901FB3146E5156263FFD394AF00BBDC5F15EE5C9820C1C704931D060560E`。
- 0.2.29 上线后的 N1 日志记录到 5 次 `Single watch TX latch stale`，证实真机固件在单守模式下不跟随 A/B 槽位交换；单守发射仍需现场用空中信号确认最终效果。

## 0.2.29 单守发射联动与接收听感修复

本版修复单守模式切换 A/B 时发射不跟随，以及接收语音卡顿和开头几秒延时偏大；未触发真实 RF 发射。

```text
PASS: 57 Python regression tests (test_radio) in 13.757s
PASS: 11 Python regression tests (test_signal_monitor)
PASS: Node worklet/page checks, including backlog trim, target recovery and end reset
PASS: Python syntax compilation (app.py, streaming.py, protocol.py)
PASS: N1 login returns HTTP 200
PASS: N1 /api/system reports 0.2.29-n1
PASS: N1 gateway connected and ready; Tailscale online
PASS: N1 radio tx_enabled=true and ptt_active=false
PASS: N1 served page returns HTTP 200 and references pcm-worklet.js?v=20261208-audio8
PASS: deployed file SHA-256 matches the source tree
```

- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.29-n1-20261207-215111`；包含 `app.py`、`streaming.py`、`static/index.html`、`static/pcm-worklet.js`。
- 本轮只覆盖上述四个文件并只重启 N1 网页服务；未重启 tailscaled，未 force-stop APK，未写入电台设置，未触发真实发射。
- 部署后文件 SHA-256：`app.py` `908170812E0FD17B58AA408D5EF44FCF8AAB365E61741D4DE277F1C8ABC41328`；`streaming.py` `F6210B07BDC984B777F2AB86C3E5A18D52245CBCD5D8D2D92E91DC9DAA066EDB`；`static/index.html` `94D407C7418B5D8E69809DCEB28522E983169617E4F506A31A80B23B52275FAC`；`static/pcm-worklet.js` `1C7CD09C0CB181564DAB1662F26663C07DA04B197730E28ED5D010D490743E4C`。
- 自动化覆盖新增：单守切换后固件工作信道滞后时的重同步路径、正常切换不触发重同步、抖动缓冲目标回落与 `end` 复位、积压追赶不中断播放。
- 仍待现场人工确认：真实切单守 A/B 后对方收到的仍是新线路（需要真实 RF 发射）；真实网络下开头延时与卡顿的主观听感。

## 0.2.28 发射工具、APK 操控台与录音菜单

本版把文字转语音、摩尔斯工具、APK 操控台与苹果风格菜单、发射许可管理、录音三点菜单、APRS 独立频率/开关、iPhone PTT 预热、双守候显示修复和 13 档自然变声合并为一次测试与一次 N1 部署。未触发真实 RF 发射。

```text
PASS: 56 Python regression tests in 10.680s
PASS: Node worklet, page syntax, TTS/Morse controls, recording menu, APK entry and 13-preset checks
PASS: Python syntax compilation
PASS: N1 login returns HTTP 200
PASS: N1 LAN and Tailscale Serve root return HTTP 200
PASS: N1 /api/system reports 0.2.28-n1
PASS: N1 gateway connected and ready; Tailscale online and Serve enabled
PASS: N1 radio tx_enabled=true and ptt_active=false
PASS: N1 /api/morse authenticated conversion returns expected code
PASS: N1 /api/tts returns audio/mpeg for the preview template
PASS: N1 edge-tts reports 7.2.3
```

- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150`；包含旧版服务文件、远程页、本机页和 `.env`，用于回滚。
- 本轮覆盖 `app.py`、`audio.py`、`morse.py`、`signal_monitor.py`、`requirements.txt`、`static/index.html` 和 `static/local-webview.html`；只重启 N1 网页服务，未重启 tailscaled，未 force-stop APK。
- 部署后远程页 SHA-256 为 `068ED2BEFEE685AF76B0667AC82C6B0546AB48BE57949B01612F28F4ECDCCE6E`，本机 WebView 页为 `D55CFB6283518301AEA5B5C93B8F53A2BF149F6029E8CA5DC63E89294F4BC7CC`，与本地源文件一致。
- 390×844 手机检查确认五个页签一行、无横向溢出；信道与频率页固定一屏、无上下滚动，信道下拉可用；录音页首屏显示最近 30 条，初始 `audio=0`，三点菜单实际可打开。
- 桌面检查确认 Live Radio 与远程讲话模块尺寸对齐，信道与频率页布局正常。
- APK `0.2.5-n1` / versionCode 7 已覆盖安装；主页面“打开操控台”可进入本机控制台，苹果风格分组菜单显示连接、发射许可、控制密钥和 Tailscale；拒绝麦克风后仍可进入只读控制台。
- 13 档自然变声为原声、4 档甜蜜女生、2 档萝莉音、2 档御姐音和 4 档低沉男声；机器人电子音已移除。自动测试只验证音频图、预设接线和 TX-only 边界，真实 RF 音色仍需人工试听。
- 录音三点菜单提供语音转文字、摩尔斯解码、下载 WAV；进入录音页不再静默批量转写，也不自动下载 WAV。摩尔斯生成与录音解码均不触发 PTT。
- 文字转语音 4 模板和摩尔斯试听只在浏览器本机播放，不写入电台，也尚未接入调制发射链路。
- APRS 独立频率和开关已完成代码与页面检查；真实空中弱信号、误报率和多路径表现仍需现场确认，当前不支持 9600 baud APRS、DCS 和数字集群信令。
- 设备信道删除通过自动测试和非破坏性冒烟检查，没有删除真实有频信道；真实设备删除仍需使用者明确确认后单独操作。

## 0.2.27 APRS / 信令识别

本版把 APRS 1200 baud、DTMF、标准 CTCSS 识别和新增只读页签合并为一次测试、一次 N1 部署；识别器只消费接收 PCM，不调用 PTT、不写电台设置，也不改变播放、录音、静音、语音识别或 Tailscale 链路。

```text
PASS: 66 Python regression tests in 9.162s
PASS: Node worklet, page syntax, five-tab mobile layout and receive-only monitor boundary checks
PASS: Python syntax compilation
PASS: N1 Python 3.10/AArch64 signal-monitor suite 11/11 in 1.368s
PASS: N1 login and LAN root return HTTP 200
PASS: Tailscale Serve root returns HTTP 200
PASS: N1 /api/system reports 0.2.27-n1
PASS: N1 gateway connected and ready; Tailscale online and Serve enabled
PASS: N1 control snapshot reports monitor available, APRS/AX.25/DTMF/CTCSS capabilities and no analyzer error
PASS: N1 monitor_clear command returns success without PTT ownership or transmission
```

- APRS 合成测试覆盖 Bell 202 AFSK、NRZI、HDLC 去比特填充、AX.25 地址、CRC-16/X.25、位置和 APRS 消息解析；损坏 CRC 不会产生报文。
- DTMF 与 CTCSS 使用已知双音和标准单音生成测试样本；白噪声回归确认不会输出 APRS 或 DTMF 事件。
- 390 px 与 320 px 临时移动预览检查通过：五个页签保持一行，报文、来源卡片和历史列表没有横向溢出。该检查只验证布局，不替代真实电台空中信号。
- 识别历史最多保留 80 条，控制页快照同步最近 24 条；后台队列最多 4 段，队列满时丢弃最旧分析任务并同步回收忙碌计数，避免接收链路被分析器反向阻塞，页面“正在分析”计数保持准确。
- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.27-n1-20261206-172331`；备份包含 `app.py`、`requirements.txt`、`static/index.html` 和 `SHA256SUMS`。队列计数修正前另备份识别器到 `/data/n7500-server/backups/pre-0.2.27-n1-hotfix-20261206-173939/signal_monitor.py`。
- 本轮覆盖 `app.py`、新增 `signal_monitor.py`、`requirements.txt` 和 `static/index.html`，不覆盖 `static/local-webview.html`。
- 服务 venv 已安装并验证 `numpy==1.26.4`（CPython 3.10 AArch64）；部署只执行 N1 停止/启动脚本，未重启 tailscaled，未 force-stop APK，未触发真实 RF 发射。
- 真实 APRS、DTMF、CTCSS 空中信号的灵敏度、弱信号误报率和多路径表现尚未人工闭环；本版不宣称覆盖 9600 baud APRS、DCS 或数字集群信令。

## 0.2.26 语音识别提速与准确率升级

本版把 SenseVoice 引擎升级、模型预热、结果缓存、最近短录音后台准备和 3 线程默认配置合并为一次测试与部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音文件保留或 Tailscale 联通逻辑。

```text
PASS: 54 Python regression tests in 8.732s
PASS: Node worklet, page syntax, transcription controls, automatic recent preparation and cache-state checks
PASS: Python syntax compilation
PASS: N1 login and LAN root return HTTP 200
PASS: Tailscale Serve root returns HTTP 200
PASS: N1 /api/system reports 0.2.26-n1
PASS: N1 gateway connected and ready; Tailscale online
PASS: N1 SenseVoice known sample first run 5.103s and cached run 0.016s with identical text
```

SenseVoice 线程实测使用 N1 四核 Cortex-A53、约 1.86 GB 内存的同一段约 8.2 秒录音：

| 线程 | 识别耗时 | 进程 RSS |
|---|---:|---:|
| 1 | 12.489 秒 | 367.8 MB |
| 2 | 6.719 秒 | 368.8 MB |
| 3 | 5.019 秒 | 387.5 MB |
| 4 | 4.259 秒 | 503.3 MB |

- 生产默认采用 3 线程：速度约为单线程的 2.49 倍，同时给网页、音频和蓝牙网关保留 CPU；4 线程更快，但会占满 N1 四核，因此仅作为高负载可选项。
- 预热后生产基准：首次 8 秒录音约 5.041 秒，第二次约 4.978 秒，缓存命中约 0.002 秒；60 秒录音约 39.565 秒，进程 RSS 约 679 MB，Swap 使用 0。
- 参数对比中 `zh + ITN` 保持已知呼号和字母数字结果；自动语种在短发射片段出现过韩文误判，因此生产固定中文，不使用自动语种。
- 识别超过 28 秒的录音会在安静位置分段，避免整段一次性送入模型造成长阻塞；这不是逐字实时字幕，长录音耗时仍随音频时长增加。
- 最近 2 条、30 秒以内录音会在进入录音页后顺序准备，不下载 WAV、不并发抢占 N1；离开录音页后不再启动新的后台任务。
- N1 正式冒烟使用临时复制到录音目录的已知样本，首次识别输出“好的好的，那你小心搬家吧，等信号好了再通联吧。这里是BG for k高。”，第二次缓存结果完全一致；测试 WAV 与临时转写缓存均已删除，未清空真实录音，未调用 PTT。
- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.26-n1-20261206-153402`；本轮覆盖 `app.py`、`transcribe.py`、`requirements.txt`、`static/index.html`，不覆盖 `static/local-webview.html`。
- 部署只执行 N1 停止/启动脚本，未重启 tailscaled，未 force-stop APK，未重建或重装 APK，未触发真实 RF 发射。
- SenseVoice 正式模型位于 `/data/n7500-server/rootfs/opt/n7500/data/sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/`；模型文件不进入 Git，Vosk 继续保留为回退。

## 0.2.25 单守 A/B 切换与录音来源

本版把单守 A/B 卡片切换、录音来源标注、信道页下拉修复和手机界面调整合并为一次部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音懒加载或 Tailscale 联通逻辑。

```text
PASS: 54 Python regression tests in 8.732s
PASS: Node worklet, single-watch A/B card switching, recording source labels and channel-picker UI checks
PASS: Python syntax compilation
PASS: Local browser channel-picker interaction: dropdown opens, value changes and editor fields refresh immediately
PASS: N1 /api/system reports 0.2.25-n1
PASS: N1 LAN and Tailscale Serve pages return HTTP 200
PASS: N1 page exposes liveStatusGrid, select_single_watch and recordingSourceLabel; old server details stay removed
PASS: N1 gateway connected and ready; Tailscale online
```

- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.25-n1-20261206-141947`；本轮只覆盖 `app.py`、`audio.py`、`static/index.html`，不覆盖 `static/local-webview.html`。
- 部署只重启 N1 网页服务，不重启 tailscaled，不 force-stop APK，不重建或重装 APK，不触发真实 RF 发射。
- 录音来源采用 WAV 同名 `.json` sidecar；来源变化时自动分段，避免 A/B 混在同一段录音。部署时既有 1045 条旧录音尚无来源标注，页面会显示“来源未记录”。
- 双守候实际信号到来时 A/B 哪一路高亮，以及单守 A/B 切换后的真实接收效果，仍需使用者在现场手动确认。

## 本机自动回归

环境：

- Windows / Python 3.12.10
- Node.js 24.21.0
- Android SDK 35 / JDK 17：用于本次 APK 0.2.4-n1 的构建与签名检查

结果：

```text
python -m unittest -v test_radio.py
Ran 54 tests in 8.774s
OK
```

覆盖内容包括：

- Gaia/Audio 协议分片、重组、转义和重同步。
- SBC 编解码、32 kHz PCM 和 mu-law 播放线路。
- 32/48 kHz 工作线程、自适应抖动缓冲、积压追赶和短突发。
- iPhone PTT 预热与麦克风保留生命周期、发射前音频图/音频唤醒顺序、页面隐藏和断线释放路径。
- PTT 变声的 14 档选项、自然 TD-PSOLA 参数、TX-only 音频图、效果参数、发射锁定和清理路径。
- 快速监听者完整接收音频突发，慢监听者不阻塞其他监听者或录音。
- 鉴权、Origin、控制台私密录音和会话处理。
- 控制台密钥 6～32 位边界、自定义、持久化和当前会话保持。
- 设备信道删除、空信道编码、当前主信道/PTT/发射保护、删除前备份、写入后读回和空槽位状态。
- 双守候设置位写入与读回、手动发射信道、接收守候 B 信道独立切换、接收侧漂移后发射信道不漂移、PTT 前重新应用手动信道。
- 双守候接收侧判定：A/B 同信道返回 `A/B`，A/B 接收分别返回 `A`/`B`，未知信道返回空；页面高亮必须依赖 `is_in_rx` 与 `rx_side`。
- 远程页与 N1 本机页的信道/A/B 下拉会保留手动选择，服务端槽位变化后才清除。
- 控制连接后自动收听、Live Radio 静音时播放增益关闭而接收链路与录音刷新保留。
- GB18030 信道名写入、清空、超长拒绝、组合写入读回，以及远程页/N1 本机页控件、输入字节估算与 ES5 兼容。
- 组合频率/功率/收发亚音写入、单次备份与逐项读回、功率/频率锁定和无 APRS 误切换。
- PTT 单一持有者、断线、静音超时和释放。
- Tailscale 登录/Serve API 的模拟状态；网页与安卓 APK 均可使用既有管理接口，后端联通逻辑保持不变。
- 录音列表仍通过既有 `/recordings` 接口读取；气泡默认不创建音频元素，点击播放才加载 WAV，未修改录音生成、WAV 格式、配额清理或录音开关消息。

Node 工作线程与网页检查：

```text
PASS: 32/48kHz capture/playback, mu-law decoding, adaptive jitter buffer,
backlog catch-up, short bursts, receive diagnostics, first-PTT iOS session guards,
natural ES5 TD-PSOLA presets, TX-only web voice effects, dual-watch receive-side,
single-watch A/B card switching, recording source labels, channel-picker retention,
lazy recording playback and UI syntax
```

Python 语法编译：

```text
python -m py_compile app.py protocol.py audio.py streaming.py tailscale_manager.py transcribe.py test_radio.py
OK
```

## 0.2.24 状态布局与短录音过滤

本版把 Live Radio 状态布局和短录音过滤合并为一次部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音生成或 Tailscale 联通逻辑。

```text
PASS: 51 Python regression tests
PASS: Node worklet, status-grid, primary-watch and short-recording filtering checks
PASS: N1 /api/system reports 0.2.24-n1
PASS: N1 LAN and Tailscale Serve pages return HTTP 200
PASS: N1 gateway connected and ready
```

- 录音列表隐藏小于 1 秒的 WAV；录音生成和配额清理逻辑不变。
- 部署只重启 N1 网页服务；未触发真实 RF 发射。

## 0.2.23 双守候开关与手机控制布局

本版修复远程页双守候开关命令并调整手机控制布局；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音生成或 Tailscale 联通逻辑。

```text
PASS: 51 Python regression tests
PASS: Node dual-watch command and mobile layout checks
PASS: N1 /api/system reports 0.2.23-n1
PASS: N1 LAN and Tailscale Serve pages return HTTP 200
PASS: N1 gateway connected and ready
```

- 远程页双守候按钮会发送 `dual_watch` 命令；未就绪或发射中会提示。
- 部署只重启 N1 网页服务；未触发真实 RF 发射。

## 0.2.22 双守接收侧与信道选择修复

本版把两个双守候相关修复合并为一次部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音生成或 Tailscale 联通逻辑。

```text
PASS: 51 Python regression tests in 8.226s
PASS: Node worklet, dual-watch receive-side and channel-picker retention checks
PASS: Python syntax compilation
PASS: N1 /api/system reports 0.2.22-n1
PASS: N1 / and /local-webview return HTTP 200
PASS: N1 gateway connected and ready
```

- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.22-n1-20261206-125346`；本轮只覆盖 `app.py`、`static/index.html`、`static/local-webview.html`。
- 部署只重启 N1 网页服务，不重启 tailscaled，不 force-stop APK，不重建或重装 APK，不触发真实 RF 发射。
- 双守候实际信号到来时 A/B 哪一路高亮，仍需使用者在现场手动确认；本版修复的是依据固件状态判定的显示逻辑。

## 0.2.21 语音转文字与原版 HT 双守候

本版把录音语音转文字、原版 HT 语义双守候、手动日/夜切换和 PTT 状态色合并为一次部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音生成或 Tailscale 联通逻辑。

```text
PASS: 51 Python regression tests in 8.300s
PASS: Node worklet, PTT prewarm lifecycle, A/B dual-watch UI, day/night switching,
      PTT state colors, speech-to-text controls, lazy recording playback and page syntax checks
PASS: Python syntax compilation
PASS: Local Vosk sample recognition, first run about 1.8s and cached run about 0.2s
PASS: N1 /api/system reports 0.2.21-n1
PASS: N1 / and /local-webview return HTTP 200
PASS: N1 gateway connected and ready
PASS: N1 Vosk engine completed one existing-recording transcription request
```

- 本地已知语音样本内容为“这是一个语音转文字测试”，识别输出一致；首次识别约 1.8 秒，缓存读取约 0.2 秒。
- N1 已部署 Vosk 中文小模型到 `/data/n7500-server/rootfs/opt/n7500/data/vosk/vosk-model-small-cn-0.22`，并补齐 `libatomic1` 运行依赖；使用一段既有接收录音实测接口返回 200 和文本，该段为无线电底噪，文本内容不代表识别准确率。
- 远程页检查确认 A/B 信道卡、PTT VFO 单选、A/B 槽位选择、双守候、静音、日/夜切换、语音转文字和设备信道删除控件存在；本机页同步具备 A/B 槽位与 PTT VFO 控件。
- N1 部署前备份位于 `/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230`；部署只覆盖服务端与网页文件，只重启网页服务，不重启 tailscaled，不 force-stop APK，不重建或重装 APK。
- 本轮自动与冒烟验证没有触发真实 RF 发射；iPhone 实机 PTT 延迟、双守候实际接收效果和自然变声音色仍需使用者手动确认。

## 0.2.20 iPhone PTT 预热与双守候 Live Radio

本版把 iPhone PTT 预热、接收常开/静音、双守候 Live Radio、接收守候信道独立切换、独立信道页签和登录页精简合并为一次部署；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、录音生成或 Tailscale 联通逻辑。

```text
PASS: 49 Python regression tests in 7.965s
PASS: Node worklet, PTT prewarm lifecycle, Live Radio dual-channel/mute UI and page syntax checks
PASS: Python syntax compilation
PASS: Local Chrome login page and four-tab control page check, no page JavaScript errors
PASS: N1 /api/system reports 0.2.20-n1
PASS: N1 / and /local-webview return HTTP 200
PASS: N1 gateway connected and ready
```

- 本地浏览器检查使用 390 × 844 视口：登录后控制页、信道与频率页签、录音页签和状态页签可切换；Live Radio 双信道、双守候、静音、PTT 单选和设备信道删除控件存在；录音页没有预先请求任何 WAV。
- 登录前 `/api/system` 返回 401 属于预期鉴权行为；登录后系统版本返回 `0.2.20-n1`。
- N1 部署只覆盖本轮修改的服务端协议、服务和远程页面文件；不重启 tailscaled，不 force-stop APK，不重建或重装 APK。
- 部署前备份位于 `/data/n7500-server/backups/pre-0.2.20-n1-20261206-113858`；部署后网关自动恢复 connected / ready。
- 本轮自动与冒烟验证没有触发真实 RF 发射；iPhone 实机 PTT 延迟、双守候实际接收效果和自然变声音色仍需使用者手动确认。

## 0.2.19 双守候、手动发射信道与信道名

本版改变设置块的双守候位、信道名的组合写入和信道页显示；未改变蓝牙 SPP、WSS 鉴权、PTT 所有权、RX 播放、录音生成或 Tailscale 联通逻辑。

```text
PASS: 47 Python regression tests in 7.615s
PASS: Node dual-watch and channel-name UI checks, including GB18030 front-end byte guards
PASS: Python syntax compilation
PASS: N1 /api/system reports 0.2.19-n1
PASS: N1 /, /local-webview and /natural-voice.js return HTTP 200
PASS: LAN and Tailscale Serve remote/local pages return HTTP 200 and expose new controls
PASS: N1 dual-watch enable, manual TX channel switch and disable; receive-side drift guard covered by simulation
PASS: N1 channel-name write/read-back and original-name restoration
PASS: N1 clear-channel read-back marks the slot empty
PASS: Final N1 static fix: LAN/Tailscale pages return 200, expose new controls, include channelNameBytes, and contain no new TextEncoder
PASS: N1 gateway connected and ready after in-app service stop/start; Tailscale online with Serve enabled
PASS: Headless Chrome recording tab: 570 bubbles, 0 audio elements, 0 WAV downloads, 0 console errors
```

- 实机验证使用第 2 信道作为原发射信道、第 1 信道作为临时切换目标；写入临时名 `N7500TEST` 后已恢复原信道名、原发射信道，并关闭双守候。
- 空信道验证使用已为空的第 3 信道再次执行删除确认，读回频率/名称均为空且 `empty=true`；该操作没有造成有效信道数据丢失。
- 录音页懒加载复验显示 570 条气泡默认 0 个音频元素、0 个 WAV 请求；远程页和本机页均无浏览器控制台错误。
- 初始部署备份位于 `/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526`；最终静态修正备份位于 `/data/n7500-server/backups/pre-0.2.19-n1-staticfix-20261206-104723`。部署中只重启 N1 网页服务；网页服务重启后安卓网关线程停留在旧状态，已用 APK 自带“停止网关并释放 PTT / 保存并启动网关”按钮只重启网关服务，未使用 force-stop，未重建或重装 APK。
- 本轮实机验证没有触发真实 RF 发射，也没有验证真实无线电上双守候接收的实际守候效果；该项仍应由使用者手动确认。

## 0.2.18 自然变声音色与合并部署

本版只改变 PTT 上行变声音色，并把 0.2.17 的录音气泡按需加载与 0.2.18 合并为一次 N1 部署；未改变蓝牙 SPP、WSS、鉴权、PTT 所有权、RX 播放、录音生成、信道写入或 Tailscale 联通逻辑。

```text
PASS: 42 Python regression tests in 6.934s
PASS: Node natural voice, worklet, TX-only effect and UI syntax checks
PASS: Python syntax compilation
PASS: Chrome local static page load for /, /local-webview and /natural-voice.js
PASS: N1 /api/system reports 0.2.18-n1
PASS: N1 /, /local-webview and /natural-voice.js return HTTP 200
PASS: N1 remote and local pages expose 14 voice options
PASS: N1 gateway connected and ready; Tailscale online with Serve enabled
PASS: N1 recording tab 521 bubbles, 0 audio elements, 0 WAV downloads, 250 ms switch
```

- 远程页和 N1 本机页均显示 14 档变声选项：原声、12 档自然音色和机器人。
- 自动检查覆盖自然 TD-PSOLA 引擎版本、流式缓冲与交叉淡入淡出参数、旧 WebView ES5 兼容写法、PTT 授权等待和释放后停止处理。
- 静态断言确认自然变声链路终止于既有 PCM 工作线程或重采样链路，不进入接收播放输出。
- 本机 Chrome 加载远程页与本机页时无页面脚本错误；静态测试中的 `/api/system` 404 来自未启动后端，不影响页面检查结论。
- 尚未自动触发真实无线电发射，也未完成 N7500 实机对新增自然音色的人耳验收；此项留待用户手动 PTT 试听。
- N1 部署备份位于 `/data/n7500-server/backups/pre-0.2.18-n1-20261206-093813`；只重启了 N1 网页服务，未重建、重装或重启安卓 APK 网关。
- 0.2.17 录音懒加载已随本版一起部署。实机检查中，521 条录音气泡默认创建 0 个音频元素、未下载任何 WAV，切换到录音页签约 250 ms。

## 0.2.17 录音气泡按需加载

本版只改远程网页录音页的气泡渲染与播放加载时机；未改变录音生成、WAV 格式、配额清理、`/recordings` 接口、刷新白名单或任何服务端与音频链路逻辑。

```text
PASS: 42 Python regression tests in 6.842s
PASS: Node worklet / UI syntax and lazy recording playback guards
PASS: Python syntax compilation
```

- 静态断言确认 `createRecordingMessage` 不再创建 `<audio>` 元素、不设置 `audio.src`，生成 30 条气泡时不会触发 WAV 元数据请求。
- 播放按钮点击后才创建音频元素并设置 `preload='auto'` 与源地址；新播放自动暂停上一条，加载失败时恢复播放按钮。
- 分页隐藏行仍会暂停其中的音频；录音刷新调用白名单保持不变。

## 0.2.16 PTT TX 变声

本版只给远程操作界面的 PTT 上行语音增加可选效果；未改变 WSS、鉴权、蓝牙、PTT 所有权、RX 音频、录音、信道写入或 Tailscale 联通逻辑。

```text
PASS: 41 Python regression tests in 6.959s
PASS: Node worklet / UI syntax and TX-only web voice effect guards
PASS: 101 unique HTML IDs, no duplicate IDs
PASS: Python syntax compilation
```

- PTT 卡片显示“变声效果 · 下次发射生效”，下拉列表为原声、低沉、机器人、高亢；默认原声。
- 静态断言确认效果图终止于既有 PCM 工作线程 `node`，不出现 `context.destination`、`playbackGain` 或 `connectAudio`，因此不会进入接收播放线路。
- 静态断言确认按下 PTT 时先锁定选择，获取麦克风并完成 capture 设置后才建立效果图；释放时停止机器人振荡器并清理 TX 图。
- 机器人调制保留 `.62` 的正增益基线并叠加 `.38` 调制，避免载波跌到零；低沉和高亢均限制了总增益。
- 自动检查只覆盖音频图边界、参数和生命周期；本轮没有自动触发真实无线电发射，也没有用 N7500 对实际音色做人耳验收。

## 0.2.15 N1 本机页面与 APK 0.2.4

```text
PASS: N1 /local-webview endpoint serves a standalone page
PASS: local page exposes original + three TX-only voice options
PASS: legacy Chromium 52 compatibility guards
PASS: APK v2/v3 signature and N1 overlay install
PASS: N1 gateway, radio, recordings and Tailscale internal status checks
```

- N1 `/local-webview` 返回 HTTP 200，页面可从 N1 本机 WebView 登录并复用既有控制接口。
- APK 名称为 `0.2.4-n1` / versionCode 6，签名证书 SHA-256 为 `7077fdd93d7f5671f072611a0428afb56f441dd5b8009636bcb7633ec8b9228`；覆盖安装后应用数据保留。
- N1 实机 `RECORD_AUDIO` 权限为已授予；本机页面入口、麦克风申请和旧页面返回流程已接入。
- N1 服务端已切换到 `0.2.16-n1`，服务状态、蓝牙网关、电台和 Tailscale Serve 均在线；部署前备份位于 `/data/n7500-server/backups/pre-0.2.16-n1-20261206-033437`。

## 0.2.14 Live radio 内聚合链路状态

本版只调整远程操作界面的状态展示位置与收听状态同步；未改变 WSS、鉴权、蓝牙、PTT、音频流、录音、信道写入或 Tailscale 联通逻辑。

```text
PASS: 40 Python regression tests in 7.065s
PASS: Node worklet / UI syntax and Live radio status guards
PASS: 101 unique HTML IDs, no duplicate IDs
PASS: Python syntax compilation
PASS: Playwright 1440 x 1040 desktop, no horizontal overflow
PASS: Playwright 390 x 844 mobile, no horizontal overflow; status pills stay inside card
```

- 网页顶部原状态行及其 CSS、移动端规则已删除。
- “电台在线 / 发射授权 / 收听开关”状态徽标位于 Live radio 卡片标题区，排在待机状态右侧；手机端自动换到下一行。
- 桌面实测卡片范围 130～878.84 px、状态徽标 604.14～849.84 px；页面宽度与视口同为 1440 px。
- 手机实测卡片范围 10～380 px、状态徽标 29～361 px；页面宽度与视口同为 390 px，三个状态均完整显示。
- 收听状态初始为“收听关闭”，并在开始收听、停止收听、PTT 自动开始收听、重连失败和状态刷新时同步。
- 服务端 `/api/system` 版本与网页显示同步为 `0.2.14-n1`。

## 0.2.13 设备信道删除与信道卡精简

本版只调整远程操作界面的信道管理文案、隐藏偏好移除和真实设备信道删除流程；未改变 WSS、鉴权、蓝牙、PTT、音频流、录音或 Tailscale 联通逻辑。

```text
PASS: 40 Python regression tests
OK
PASS: empty channel 25/27-byte encoder
PASS: current main channel / PTT owner / radio TX delete guards
PASS: original channel block backup and readback confirmation
PASS: HTML / JavaScript syntax and no legacy channel-visibility controls
PASS: Python syntax compilation
```

- `empty_channel()` 生成与 N7500 参考空信道一致的 25/27 字节数据块：第 0 字节为槽位号，第 13 字节为 `0x40`（高功率、窄带），其余为零。
- 删除前拒绝当前主信道、PTT 占用和电台正在发射；写入前再次读取电台状态，缩小状态变化窗口。
- 原始信道块先写入 `backups/*-clear-chN.json`，随后通过既有 RPC 14 写入空信道，再通过 RPC 13 回读，只有频率归一零且名称为空才报告成功。
- 网页按钮改为“删除设备信道”，当前信道不再显示“主工作信道：”前缀；删除说明、隐藏恢复区、组合写入说明和页脚安全边界段已移除。
- 写入按钮同步改为“修改频率并切换”；`channel_preferences.json` 不再读取或更新，旧文件保留但不删除。
- 服务端 `/api/system` 版本与网页显示同步为 `0.2.13-n1`。

## 0.2.12 恢复网页端 Tailscale 登录

本版只恢复远程操作界面的 Tailscale 管理入口，复用既有登录与 Serve API，不改变鉴权、WSS、蓝牙、PTT、音频流、录音、信道写入或 Tailscale 后端联通逻辑。

```text
PASS: Tailscale login and Serve API regression tests
PASS: Node worklet / UI syntax and web Tailscale control guards
PASS: HTML duplicate-ID check
PASS: Python syntax compilation
```

- 网页恢复“生成 Tailscale 登录链接”“打开 Tailscale 登录页”和“启用 Tailscale 网页访问”按钮。
- 等待登录期间，一次性登录链接仅在当前页面内存中保留；登录完成后清除，不显示或不写入日志、本地存储。
- 网页和安卓 APK 可同时保留各自的 Tailscale 管理入口，两者调用同一套现有接口。
- 服务端 `/api/system` 版本与网页显示同步为 `0.2.12-n1`。

## 0.2.11 录音页单页聊天与结束刷新

本版只调整远程操作界面的录音页显示与刷新时机，不改变录音读取接口、录音生成、音频流、WSS、鉴权、蓝牙、PTT、信道或 Tailscale 联通逻辑。

```text
PASS: Python regression tests
PASS: Node worklet / UI syntax and single-page recording refresh guards
PASS: HTML duplicate-ID and JavaScript syntax checks
PASS: Python syntax compilation
PASS: Playwright real 390 x 844 viewport with 60 recordings
```

- 删除“全部 / 接收 / 发射”方向筛选、计数、刷新录音按钮和自动录音选择框。
- 删除方向、分段和录音保存说明；录音页保持单页聊天室时间线。
- 首次控制连接加载已有录音；之后只在 RX 接收结束、TX 发射结束或本地 PTT 释放后刷新。
- 删除每 20 秒读取 `/recordings` 的轮询，空闲期间不再请求录音列表。
- 首屏最近 30 条、向上每次最多加载 20 条更早录音，并且仍按浏览器本机时区显示。
- 真实 390 x 844 CSS 视口验证：页面和录音聊天无横向溢出，卡片边界为 10～380 px，气泡无裁切；60 条模拟录音首屏显示 30 条，第一次加载变为 50 条，第二次加载变为 60 条。
- 真实 390 x 844 视口静置 21 秒，`/recordings` 请求增量为 0；模拟一次接收结束后，录音列表只请求 1 次。登录前对 `/recordings` 的一次 401 探测属于既有会话检查，不产生空闲轮询。
- 服务端 `/api/system` 版本与网页显示同步为 `0.2.11-n1`。

## 0.2.10 收听入口前置与录音增量加载

本版只调整远程操作界面的卡片位置和录音时间线显示分页，不改变录音读取接口、录音生成、音频流、WSS、鉴权、蓝牙、PTT、信道或 Tailscale 联通逻辑。

```text
PASS: 40 Python regression tests
PASS: Node UI syntax check
PASS: 106 unique HTML IDs, no duplicate IDs
PASS: Python syntax compilation
```

- “收听音频”卡位于状态页签首位，原有音质、播放模式、开始收听、扬声器测试和音频诊断控件全部保留。
- 录音时间线首屏只显示最近 30 条；下拉到顶部或点击顶部按钮时每次最多加载 20 条更早录音。
- 加载更早录音时按滚动高度差保持当前可见位置，不跳回时间线顶部。
- 服务端 `/api/system` 版本与网页显示同步为 `0.2.10-n1`。

## 0.2.9 录音页签进入时定位最新

本版只调整“录音”页签进入后的聊天时间线滚动位置，不改变录音读取、录音生成、音频播放、WSS、鉴权、PTT、蓝牙、信道或 Tailscale 联通逻辑。

```text
PASS: 40 Python regression tests
PASS: Node worklet / UI syntax and recording-tab scroll guards
PASS: Chrome headless 390 x 844 and 1440 x 900 recording-tab scroll
PASS: Python syntax compilation
```

- 进入或切回录音页签时，页签显示后立即把录音聊天容器定位到最底部，并在两帧内校正布局变化。
- 页面首次打开录音页签、录音列表首次加载完成时，仍定位到最新录音。
- 用户停留在录音页签并向上回看时，新录音不会强制抢走当前位置；离开后再次进入才会重新定位最新。
- Chrome 无头浏览器已用 390 x 844 手机和 1440 x 900 桌面试跑，首次进入及从控制页切回录音页均停在最新一条；不需要改动音频播放器或录音接口。

## 0.2.8 iPhone 刷新后首次 PTT 音频会话修复检查

本版只调整远程操作界面的首次触摸音频准备顺序，以及麦克风申请失败时的提示；不改变 WSS、鉴权、蓝牙、PTT 持有权、接收音频、录音或信道写入联通逻辑。

```text
PASS: 40 Python regression tests
PASS: Node worklet / UI syntax and first-PTT session guards
PASS: Python syntax compilation
```

- 静态断言确认首次 PTT 在触摸手势中只创建音频上下文，不提前恢复播放或播放无声媒体。
- 静态断言确认音频会话先切换为 `play-and-record`，并且 `getUserMedia()` 成功后才建立采集音频工作线程。
- 短按时若麦克风权限尚未返回，已确认代码会立即停止迟到的麦克风轨道，不发起 PTT。
- iPhone 刷新 Tailscale 地址后立即首次按 PTT 的音频会话错误仍需 N1 与实体 iPhone 现场复验；本版不宣称实机问题已经彻底闭环。

## 0.2.7 Apple 风格单页页签界面检查

使用 Edge 无头浏览器连接本机临时测试站，并以模拟的电台状态、系统状态和录音列表检查真实页面外壳。结果：

```text
PASS: Apple-style segmented tabs, control / recording / status panels,
light and dark appearance, 1440 px desktop, 390 px mobile,
keyboard navigation, legacy hash routing, status badge refresh,
responsive geometry and zero horizontal overflow
```

- 默认进入“控制”页签；三个页签点击、左右方向键、Home 和 End 均可正确切换。
- 控制页保留电台状态、PTT、收听音频和“信道与频率”组合写入卡；录音页显示 4 条模拟 RX/TX 对话，计数为全部 4、接收 2、发射 2。
- 状态页集中展示网页服务、安卓蓝牙网关、电台链路、控制台访问密钥、发射许可和 Tailscale；这些状态来自原有 `/api/system` 路径，本次只改变分组与展示。
- 深色模式、磨砂导航和大圆角样式已生效；桌面和 390 px 手机页面均无横向溢出，手机录音控件无裁切。
- `#recordingsSection`、`#n1Settings`、`#channelsSection`、`#tailscaleSection` 旧链接均自动进入正确页签。
- 修复了状态徽标重复显示“检测中 + 在线”“读取中 + 已关闭”等初始文字的问题；仅修改状态文字刷新方式。
- 页面无脚本错误或控制台错误；HTML 解析器检查通过。

本次截图和浏览器检查使用模拟数据，用于验证界面外壳行为；不替代 N1 实机上的真实录音播放、蓝牙控制、PTT 或 Tailscale 联通验收。

## 0.2.4 录音聊天室界面检查

使用 Edge 无头浏览器和模拟录音列表，分别检查 1440 px 桌面与 390 px 手机布局：

```text
PASS: empty state, RX/TX bubble layout, local date/time grouping,
filters and playback pause, audio/download controls, append-only refresh,
record WS switch, 20-second polling/reconnect source, responsive layout
```

- 空录音列表能结束“正在读取”并显示空状态。
- RX 显示在左侧，TX 显示在右侧；UTC 文件名按浏览器本机时区转换为日期和时分秒。
- “全部 / 接收 / 发射”数量正确，隐藏方向时对应播放器暂停。
- 每段录音都有播放器和独立 WAV 下载按钮；新增文件只追加气泡，不重建已有节点。
- 自动录音开关仍发送原有 `{"type":"record","enabled":...}` WS 消息；20 秒刷新、启动加载和断线重连代码保持原样。
- 桌面信道卡、手机录音卡和筛选控件均无横向溢出或裁切，页面无脚本错误。
- 登录前原有 `/recordings` 探测会返回一次预期 401，随后登录建立控制连接；该既有逻辑未修改。

此检查使用浏览器的模拟录音数据，用于验证界面和前端行为，不等同于 N1 实机上生成、播放和下载真实录音的最终验收。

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

## 0.2.6 N1 本机回环部署实机验证

验证环境：N1 `192.168.0.42`（p230，Android 7.1）、APK `0.2.3-n1` / versionCode 5、服务端与网页 `0.2.5-n1`、本机网关地址 `ws://127.0.0.1:8081/gateway`。

已确认：

- APK 构建和覆盖安装成功，升级后应用数据保留；签名证书与设备原 APK 一致，v2/v3 签名校验通过。
- APK 当前界面显示“蓝牙与服务器已连接 · 等待网页控制”。
- 现场读取 `/api/system` 返回：`gateway.connected=true`、`gateway.ready=true`、`radio.recording=true`、`radio.tx_enabled=true`、`radio.ptt_active=false`、`tailscale.running=true`、`tailscale.online=true`、`tailscale.serve=true`，服务端版本为 `0.2.5-n1`。
- 局域网地址 `http://192.168.0.42:8081/` 和 Tailscale Serve 地址 `https://n7500-n1.tail7f8d52.ts.net/` 均返回 HTTP 200，页面正文大小均为 103532 字节。
- 已恢复厂家蓝牙服务 `com.kehdev.kehdevmanger = enabled`；停止并重新启动安卓网关后，蓝牙与服务器连接仍然正常。
- APK 中“控制台访问密钥”“发射许可”“Tailscale”三个管理模块均已在 N1 实机显示，布局和连接状态正常。

本次未触发真实 PTT，也未在不登录控制台的情况下重新验收 APK 内 Tailscale 管理按钮；Tailscale 运行、在线与 Serve 状态已通过 `/api/system` 现场读取确认。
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

本次已在 Windows 使用 JDK 17 和 Android SDK 35 成功构建 `0.2.4-n1` / versionCode 6 签名 APK。签名证书 SHA-256 与设备原 APK 一致，v2/v3 签名校验通过，并通过 `adb install -r` 覆盖安装，应用数据保留。仓库不提交 APK；后续重建仍应使用同一签名证书。该版本最低支持 Android 7.1（API 25），以兼容 N1 实机。

## 发布结论

- **源码级自动回归：通过。**
- **录音聊天室桌面与手机界面检查：通过（模拟录音数据）。**
- **`0.2.7-n1` Apple 风格单页页签界面、深色模式、键盘导航与旧锚点兼容检查：通过（模拟状态与录音数据）。**
- **安卓 APK `0.2.4-n1` 当前源码构建、签名与覆盖安装：通过。**
- **N1 本机回环连接、管理模块显示、页面可达性与 Tailscale Serve：通过。**
- **N1 `0.2.19-n1` 双守候、手动发射信道、信道名与空信道显示：通过。**
- **`0.2.28-n1` TTS/Morse 接口、录音三点菜单、APRS 独立频率/开关、13 档自然变声和手机/桌面页面：自动与 N1 冒烟通过。**
- **安卓 APK `0.2.5-n1` / versionCode 7 构建、签名、覆盖安装、操控台入口和无麦克风只读流程：通过。**
- **`0.2.27-n1` APRS/DTMF/CTCSS 合成信号、只读边界、来源标注、历史与五页签移动布局：通过。**
- **N1 `0.2.28-n1` 登录、版本、网关、Tailscale、摩尔斯与文字转语音接口冒烟：通过。**
- **N1 `0.2.27-n1` 识别器专项、页面可达性与 `monitor_clear` 冒烟：通过。**
- **真实 APRS/DTMF/CTCSS 空中信号、弱信号误报率与多路径表现：待现场人工确认；不宣称支持 9600 baud APRS、DCS 或数字集群信令。**
- **PTT/发射现场人工测试：使用者的既有反馈为通过；本次升级未重复触发真实发射。**
- **文字转语音和摩尔斯：本机试听通过；尚未接入 TX 调制链路。**
- **PTT 变声：自动边界与生命周期检查通过；真实 N7500 RF 音色人工试听待复验。**
- **N1 Python 3.10 大突发专项：待实机重跑。**
- **iPhone 远程接收人耳闭环：待最终复验。**
- **真实信道删除：未删除真实有频信道，待明确确认后单独操作。**
- **仓库不附 APK 二进制。**
