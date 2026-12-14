# 验证记录

验证日期：2026-12-10
发布版本：`0.4.3-n1`（服务端/网页本地通过测试，**未部署**；安卓 APK 仍为 `0.3.1-n1` / versionCode 9）

本文件刻意区分“自动回归通过”“现场人工确认”和“尚未闭环”的验证范围。

## 0.4.5-n1 HT 云端房间 + Opus 导出（2026-12-14）

```text
PASS: Python 119/119（新增 test_htroom.py 11 项：RTP/NBSS 往返、心跳体、控制扩展、
      JWT uid、未登录 401、错误口令 401、房间列表与「记住账号」、进/退房间、
      /htroom WebSocket 上报 room_ready 且 μ-law 上行转成 32 kHz PCM）
PASS: 协议工具在 N1 实测：grpcio 1.86.0 / protobuf 7.37.0 / msgpack 1.2.4
      （aarch64 wheel 离线安装，PyPI 直连从设备 pip 取不到版本）
PASS: N1 上真实调用 rpc.benshikj.com:800：TLS 握手 + /benshikj.User/Login 返回
      ErrNameOrPassword（服务端把该错误解码为「账号或密码不正确」），
      证明 gRPC 方法名、Protobuf 描述符与 metadata 全部正确
PASS: 浏览器验收 work/prod_room_check.cjs 9/9：页签出现「房间」、面板与登录卡片可见、
      未登录徽标、错误账号被拒绝并留在登录卡片、无 JS 异常
PASS: 录音「下载 Opus」：存储为 .ogg 时直接返回原文件（OggS），
      老 .wav 录制 ?format=opus 一次性转码（新增 test_legacy_wav_recording_exports_opus）
未闭环: 用真实 HT 账号进房间、双向语音与成员刷新需要账号配合验证
未闭环: 房间 PTT 与电台 PTT 同时按下未做互斥压力测试（界面上已阻止同时按）
```

## 0.4.4-n1 录音改存 Opus（2026-12-14）

```text
PASS: Python 107/107（新增 test_opus_recording_exports_wav_and_transcribes +
      test_recorder_stores_opus_and_exports_wav；多例按 .ogg + recording_duration 改写）
PASS: 真实录音实测（N1 线上 3 段 RX，BR4AA）：
      99% 能量 < 2.5 kHz，99.9% < 3.5 kHz，>4 kHz 仅 0.02%
      WAV 32k PCM 62.5 kB/s → Ogg/Opus 16k 24 kbps 3.2 kB/s（887 KB → 46 KB，1/19）
PASS: 设备侧能力探测（N1 chroot 内 PyAV 16.1.0）：libopus + ogg muxer 可用，
      2 秒 PCM 编码 0.18 s（约一个核的 9%）
PASS: 长时频谱对比：16k/24 kbps 与源 PCM 的 200 Hz–3.5 kHz 长时谱平均差 0.2 dB
PASS: 部署到 N1（0.4.4-n1，2026-12-14 14:14，GATEWAY=True/True）后实测：
      旧 83 段 .wav 与新 .ogg 混存共 100 条；新录音 17 段，中位 3.17 kB/s
      （15.4 s / 50 KB），与设计一致
      播放：GET /recordings/x.ogg → Content-Type audio/ogg，返回 OggS 原始字节（不转码）
      导出：GET /recordings/x.ogg?format=wav → RIFF，32 kHz/16 bit/单声道 349518 B
      （同一段 5.46 s 存储仅 17133 B，导出放大 20 倍属预期）
      摩尔斯：对 .ogg 调 /morse 返回 "DE BR4AA"（走临时转码路径，正确）
      语音识别：对注入的真实语音 .ogg 返回完整中文转写，临时 WAV 用后即删
未闭环：主观听感 ABX 未做（用长时频谱与分段指标替代）。
```

## 0.4.3-n1 用户名密码登录与按账号权限（本地）

```text
PASS: Python 96/96（test_radio + test_auth + test_signal_monitor）
      —— 覆盖 PBKDF2 存取/校验、用户名与密码规则、owner 引导幂等、
      owner 不可停用/降权/删除、停用即断会话、改密后旧密码失效、
      owner 专用接口 403、以及 WS 侧 ptt_start / squelch / dual_watch 被拒
PASS: Playwright 18/18（work/auth_ui_test.cjs，430×900，本机 Chrome）：
      登录页双输入框、错密码提示、owner 登录、账号卡片、owner 建两个账号、
      退出回登录页、只读账号 PTT 禁用且提示「当前账号无权发射」、
      只读账号信道页签隐藏 + 双守候锁定 + 无账号管理卡片、
      可发射账号 PTT 可用但仍无电台设置权、无 pageerror
PASS: 向后兼容：老式 {"token": ...} 登录仍等价 owner（APK 不改）
已部署（2026-12-10 15:33–15:46，N1 实机）：
  PASS: deploy/n1-update.ps1 推送 19 文件 + auth.py，SHA-256 全量校验一致
  PASS: 线上 Playwright 13/13（work/prod_check.cjs，直连 http://n7500-n1:8081）
  PASS: owner BI4BYF 登录、只读账号 PTT 禁用 + 信道页隐藏 + 无账号管理入口、
        错误密码被拒、无 JS 异常
  PASS: 网关重连 gateway=True/ready=True，Tailscale serve 200
修复：登录前 me 为空会把 PTT 锁成「当前账号无权发射」，拿到身份后未还原，
      owner 界面误显示为只读（按钮实际可点）。已在 applyPermissionGates 的
      canPtt() 分支里还原文案与 disabled 状态。
遗留：CONTROL_TOKEN 仍等于呼号（旧式 {"token"} 登录等价 owner），建议在
      「设置 → 访问密钥」改成随机串。
### 0.4.3-n1 追加：设置记忆（2026-12-10 16:11，N1 实机）

```text
PASS: Python 106/106（新增 server/test_operator_memory.py 10 项：
      首次记录并跨实例读回、未就绪不写盘、开关持久化、按记忆回放、
      关掉开关不回放、跳过不存在的信道、单步失败不影响后续、录音状态回放、
      摘要文案）
PASS: 线上复现与修复验证（N1）：人工把记忆写成「禁噪 4」→ 重启服务 →
      在 App 点「保存并启动网关」→ 日志「网关重连后已恢复上次设置：禁噪」，
      电台禁噪由 9 变为 4，确认回放链路真实生效；随后改回 9 并写回记忆。
PASS: 线上 Playwright 13/13（work/prod_check.cjs）仍全过
事故与根因：手机 App 自己生成 `<16 位>:<48 位>` 网关密钥后被写进 prefs，
      而服务端只接受 ≤32 位密钥，重连时 401 循环 → 电台离线；本次放宽到 128 位，
      并把 .env 与 App 输入框统一成同一把 32 位密钥。
遗留：.env 的 CONTROL_TOKEN 仍等于呼号（旧式 {"token"} 登录等价 owner）。
```

尚未闭环：手机端（4G/内网）真实登录体验与分享链接实测
```

## 0.4.2-n1 左右滑动切页（本次发布）

```text
PASS: Node 断言：activate 接受 slide 方向、双向动画关键帧、滑动避让选择器、
      水平主导判定、60 px / 700 ms 阈值、路由激活、touchcancel 清理
PASS: Playwright 12/12：左滑进下一页、右滑回上一页、地址栏锚点更新、
      纵向拖动/短距不切换、滑块与 PTT 手势不切换、屏幕边缘交给 iOS、
      最后一页右滑回退、动画方向 class 正确、无 pageerror
PASS: Python 80/80（test_radio.py + test_signal_monitor.py）回归无退化
```

现场未做：真实 iPhone Safari 上的触摸手感与 iOS 系统返回手势边界需使用者确认。

## 0.4.1 试听电码音高跟随发射

```text
PASS: Playwright 6/6：试听 buffer 长度 = TX PCM 帧数、sampleRate=32 kHz、
      逐样本误差=0（bit-exact）、音高 700→1000 Hz 时 TX 音确有变化、无 pageerror
PASS: 回归 morse_sidetone_test 9/9、morse_tx_test 8/8
PASS: Node 断言新增 2 条、Python 80 项
PASS: 线上 0.4.1-n1：试听走 morsePcmBytes、共用 morsePcmToBuffer、旧 oscillator 路径=0、提示动态 Hz
```

## 0.4.0 摩尔斯发射本地侧音

```text
PASS: 本地 Playwright 9/9：开关默认开、PCM 帧精确播放（40 帧）、关开关不播、stop 停源、
      localStorage 持久化、真实发射流程启动并结束侧音、仍发出 51 帧码音、无 pageerror
PASS: Node 断言新增 4 条（开关默认开 / 播放发射 PCM / 结束停源 / 偏好持久化）
PASS: Python 80 项
PASS: 线上 0.4.0-n1：morseSidetone 控件、播放调用、localStorage 键均存在
NOT VERIFIED: 真机听感（iOS/Android 音量与静音拨片需现场确认）
```

## 0.3.9 电码音高 10 Hz 一档

```text
PASS: Node 断言：morsePitch 滑杆 step="10"
PASS: 线上 0.3.9-n1：morsePitch step=10 出现 1 次、旧 step=50 为 0
PASS: Python 80 项；Node 断言全过
```

## 0.3.8 摩尔斯/SSTV 发码握手

```text
PASS: 本地 Playwright 8/8：只发一次 ptt_start、实际发出 112 帧码音、末尾只松一次 PTT、按钮回到「发射」
PASS: 服务端不授权时不发任何码音、明确报错、仍释放 PTT
PASS: 无 pageerror
PASS: Node 页面断言全过（含新增的 expectingPttGrant / active&&held 检查）
PASS: Python 80 项
PASS: 线上 0.3.8-n1：expectingPttGrant=5 处、旧取消逻辑=0、SSTV 走 waitForPttGrant
NOT VERIFIED: 真机射频发射（需用户手动按 PTT）
```

## 0.3.7 摩尔斯尾音与碎片

```text
PASS: 20261209T072929-rx（完整报文）线上 -> "DE BR4AA"
PASS: 20261209T072927-rx（0.64 s 碎片）线上 -> ""（不再显示孤立 E）
PASS: 合成用例：正文后加一个词间隔外的提示音点，解码仍为 DE BR4AA
PASS: Python 80 项（新增 2 项）；合成回归 21 组
```

- 说明：15:29 那批是两条相邻录音，0.64 秒的碎片此前被单独解成 E，与完整那条并排显示，看起来像"多了一个尾字母"。

## 0.3.6 摩尔斯解码与发码

```text
PASS: 真实录音 20261209T072929-rx（BR4AA，880 Hz，20 WPM）线上接口返回 "DE BR4AA"
PASS: 合成回归 21 组：600/700/800/880/1000 Hz × 12/20/28 WPM，含白噪声 0.02/0.05/0.09，全部字符级正确
PASS: 码表唯一性（W=.--），重复码在 import 时直接抛错
PASS: Python 78 项（新增 3 项：侧音自适配 / 速率自适配 / W 不等于 A）
PASS: 前端断言：发码幅度 0.68、尾部 260 ms 延迟
```

- 现场验证：2026-12-09 15:29:29 那段录音由 BR4AA 在 880 Hz 发出，修前解出 `E E`，修后解出 `DE BR4AA`。
- 未闭环：发码侧（0.68 幅度 + 等 arm + 尾部静音）需要真实空中确认；建议下次与 BR4AA 约定测试，问对方抄收质量。

## 0.3.5 日夜切换移入设置页

```text
PASS: 浮动 #themeToggle 已移除（HTML 与 CSS 均无）
PASS: 五页签文案 = 控制|信道|APRS|录音|设置
PASS: 开关位于 panel-status 的「界面显示」卡片；切换 → data-theme=dark、localStorage=n7500-theme=dark
PASS: 刷新后仍为深色且开关保持开启；再切回浅色正常
PASS: 线上 0.3.5-n1：themeSwitch=1、themeToggle=0、设置页签存在
PASS: Node 断言更新通过；Python 75 项
```

## 0.3.4 修复发射提示音

```text
PASS: 连续两轮真实时序（held=true → ptt:true → release() → ptt:false）每轮都是 2 声起音 + 2 声收音
PASS: context.suspend() 后收到 ptt:true → resume + 120 ms 延迟后仍播放 2 声
PASS: 重复 ptt:true 不重放；ptt:false 之后的 ptt_end 不重放
PASS: 线上 0.3.4-n1 页面含新分支、旧条件已消失（源码字符串核对）
PASS: Node 断言更新并通过；Python 75 项
```

- 现场待确认：真机连续发两三次，是否每次都听到「升—降」一对音；iPhone 上松手后延迟 120 ms 是否能接受。

## 0.3.3 发射提示音与 200% 音量

```text
PASS: 滑杆 max=200；拉到 200% → playbackGain/directGain 增益 2.0，标签「200% 增强」，localStorage 持久化
PASS: ptt:true（已在按住状态）→ 两声 740→1180 Hz；重复 ptt:true 不重放
PASS: ptt:false → 1180→740 Hz；紧随其后的 ptt_end 不再响第二遍
PASS: 静音接收时提示音仍播放（cueGain 独立于 rxVolume/rxMuted）
PASS: limiter（DynamicsCompressor −4 dB / 12:1）串在两条播放链路前
PASS: 线上 0.3.3-n1 只接收验证 5/5：版本、滑杆、节点、150%→1.5 增益、无 pageerror
PASS: Node 断言新增 6 条；Python 75 项
```

- 现场未做：真实 RF 发射（按项目原则只由使用者手动 PTT），所以提示音在真机扬声器上的听感、以及提示音是否被上行轻微拾取，需现场确认。
- 若现场觉得提示音偏大或偏小，改 `cueGain.gain.value`（当前 0.22）即可。

## 0.3.2 网页后台释放麦克风与扬声器

```text
PASS: 本地 Chromium（模拟麦克风）— 开始收听 → context.state=running、音频 socket=1、麦克风 track=live
PASS: 页面转 hidden → bgAudioReleased=true、context.state=suspended、socket=null、麦克风 track 全部停止、pttPrepared=false
PASS: 回到 visible → released=false、context.state=running、音频 socket 重新连接（无需刷新）
PASS: 关闭「后台释放音频」后转 hidden → context 仍 running、socket 保持连接
PASS: 开关状态跨刷新持久化（localStorage n7500.backgroundRelease）
PASS: 线上 0.3.2-n1（https://n7500-n1.tail7f8d52.ts.net）同一流程 6/6，无 pageerror
PASS: Node 页面断言 4 条新增项全过；Python 75 项全过
```

- 说明：Playwright 无法让真实标签页进入 hidden（每个 page 独立窗口且始终保持可见），测试用重定义 `document.hidden` + 触发 `visibilitychange` 的方式走同一条处理路径；真实浏览器的可见性事件由内核保证。
- 尚未闭环：真机（iPhone Safari / Android Chrome）切 App 后长于 1 分钟再回来，iOS 偶发要求一次点触才能恢复播放（既有的自动播放策略限制，沿用 pointerdown 兜底）。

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
