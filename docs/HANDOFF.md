# 交接文档

> **⚠️ 本文件写于 2026-12-10（0.4.3-n1），部分状态已过时。**
> **最新交接、当前线上状态、接手步骤与经验总结请先看 [`交接说明-2026-12-27.md`](交接说明-2026-12-27.md)**；ESP32 机头制作包见 [`../firmware/esp32-head/README.md`](../firmware/esp32-head/README.md)。

更新日期：2026-12-10 15:20
当前版本：**`0.4.3-n1`**（服务端/网页 `0.4.3-n1`，本地已通过测试、**尚未部署到 N1**；网关应用仍是 `0.3.1-n1` / versionCode 9，本轮未改 APK）

---

## 1. 系统概况（一句话）

**一台安卓设备**（插着 VR-N7500）同时跑「网关应用（APK，蓝牙）」和「服务端（Python，网页+录音+APRS）」；
其他设备（手机/电脑/平板）只用浏览器，通过局域网或 Tailscale 访问。

```
VR-N7500 ──蓝牙──▶ 安卓设备
                    ├─ 网关应用（APK）：蓝牙 SPP + SBC 音频，PTT 授权
                    └─ 服务端（Python, 127.0.0.1:8081）：网页、音频转发、录音、APRS、Tailscale
                              ▲
                              └── 浏览器（局域网 / Tailscale）
```

## 2. 当前运行状态（最后一次核对 2026-12-10 部署后）

| 项 | 值 |
| --- | --- |
| 服务端版本 | `0.4.2-n1`（`/api/system` 回读） |
| 网关 | `connected / ready = True / True` |
| 电台 | 已连接，`ptt_active=false`，`tx_enabled=true` |
| Tailscale | online，Serve 开启，`https://n7500-n1.tail7f8d52.ts.net/` 返回 200 |
| 网关应用 | `0.3.1-n1`（versionCode 9），首页显示「蓝牙与服务器已连接」；服务端卡显示「运行中 · 127.0.0.1:8081」 |
| 开机自启 | 网关应用内「开机自动启动服务端」**已开启** |
| 最近备份 | `/data/n7500-server/backups/pre-0.4.2-n1-20261210-105431`（18 文件，SHA-256 全一致） |

> **关闭电脑不影响这套系统**：服务端与网关都跑在那台安卓设备上，PC 只是部署工具。

> 远程仓库状态：**已同步**（`main` = `7b6cab1`，含 0.4.2-n1）。GitHub 推送依赖网络/代理，
> 若下次 push 失败，先确认 `127.0.0.1:7890` 代理是否在运行，或试 `git -c "http.https://github.com.proxy=" push origin main`。

## 3. 目录与部署

```
本机仓库  C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\N7500-Remote-public
├─ server/            服务端（app.py / protocol.py / audio.py / static/…）
├─ android/           网关应用（Java，gradle）
├─ deploy/            n1-update.ps1（部署）、make-release.sh（出包）、build-demo.py（模拟器）
├─ docs/              INSTALL / FEATURES / N1-DEPLOYMENT / HANDOFF
├─ dist/              发布包（APK + 服务端 tar + SHA256SUMS）
└─ site-demo/         公开演示页源文件

安卓设备
/data/n7500-server/
├─ rootfs/            proot 根文件系统（/opt/n7500 = 服务端 + venv + .env + data/）
├─ start.sh stop.sh   启停脚本（服务端 + tailscaled）
├─ server.pid         PID 文件
├─ backups/           每次部署前的快照（62 份）
└─ rootfs/opt/n7500/server.log   运行日志（网关应用内可直接看最近 80 行）
```

**部署**（PC → 设备，adb）：

```powershell
cd N7500-Remote-public
./deploy/n1-update.ps1      # 预检版本 → 备份 → 推送 → SHA-256 校验 → 重启 → 版本核对
```

**出包**：

```bash
ANDROID_HOME=C:/Android bash deploy/make-release.sh   # APK + tar + 校验
```

**APK 构建环境**（本机已装好）：JDK 17 + Android SDK 在 `C:\Android`
（`platform-tools` + `platforms;android-35` + `build-tools;35.0.0`），`android/local.properties` 写 `sdk.dir=C:/Android`。

## 4. 密钥与凭据位置

| 内容 | 位置 |
| --- | --- |
| `CONTROL_TOKEN`（owner 初始密码） | 设备 `/data/n7500-server/rootfs/opt/n7500/.env` |
| 账号库（用户名 / 密码哈希 / 权限） | 设备 `DATA_DIR/users.json`（0600，PBKDF2，无明文） |
| `GATEWAY_TOKEN`（网关配对，6 位） | 同上 `.env`；应用内掩码显示 |
| Tailscale 登录 | 设备上的 tailscaled，状态页可重新生成登录链接 |
| 发射授权 | 网关应用「发射」卡片，持久化到 `.env` 的 `TX_ENABLED` |

> 仓库**不提交** `.env`、证书、APK 签名材料。

## 5. 本轮（0.4.3）做了什么

**用户名 + 密码登录，按账号开关「发射（PTT）」与「电台设置」**

需求原话：把登录改成用户名加密码，方便把内网链接发给别人各自登录；并且给每位用户加
「PPT（PTT）功能」和「电台设置功能」的开关。

- 新增 `server/auth.py`：`UserStore`（账号库 `DATA_DIR/users.json`，原子写入、0600）、
  `Sessions`（内存会话，重启即退出）、`permissions_of()`。密码 PBKDF2-HMAC-SHA256，
  210000 次迭代、每账号独立盐；缺失用户也走一遍哈希，避免用响应时间探测用户名。
- 权限只有两项，语义与前端一一对应：
  | 权限 | 关掉之后 |
  | --- | --- |
  | `ptt` | PTT 按钮禁用并显示「当前账号无权发射」；服务端拒绝 `ptt_start`，上行音频无从发起 |
  | `settings` | 隐藏「信道」页签；控制页双守候/禁噪/A-B 路写入/发射线路选择、APRS 页监听开关全部锁定；服务端拒绝 `tune/select/select_tx_channel/select_rx_channel/set_watch_channel/power/clear_channel/dual_watch/select_tx_vfo/select_single_watch/region/squelch/aprs_watch/monitor_set/diagnostics` |
- 新接口：`GET /api/me`、`POST /logout`、`GET|POST /api/users`、
  `PATCH|DELETE /api/users/{name}`、`POST /api/password`；账号管理、控制密钥、真实发射总开关、
  Tailscale 操作一律 owner 专用。`/api/system` 额外返回 `user` 身份。
- 兼容：`POST /login {"token": ...}` 仍等价 owner 登录，安卓 APK 无需改动；旧测试 80 项全绿。
- 防锁门：首次启动若没有账号库，用 `CONTROL_TOKEN`（或 `OWNER_PASSWORD`）建 owner，
  用户名默认 `admin`。`OWNER_USER` / `OWNER_PASSWORD` 为可选环境变量。
- 会话治理：停用 / 删除 / 改密立即清掉该账号的会话（改自己密码保留当前页）；
  owner 不能被停用、降权或删除。
- 前端（三份页面同步）：登录卡改为用户名 + 密码；设置页新增「当前账号」（用户名/权限/改密/退出）
  与 owner 专用「账号与权限」（行内开关、停用、重置密码、删除、新增表单）；
  `applyPermissionGates()` 统一锁控件并派发 `n7500:perms`，页签模块据此重算可达页面；
  `press()` 与 `send()` 双重拦截，服务端仍是最终边界。
- 演示页（`/demo`、`simulator.html`、`site-demo`）内置 3 个示例账号，账号操作不落库。
- 测试：`server/test_auth.py` 16 项（哈希、规则、store、会话、接口、WS 拒绝）；
  后端 `test_radio + test_auth + test_signal_monitor` = **96 项通过**；
  `work/auth_ui_test.cjs`（Playwright + 本机 Chrome，430×900）**18 项通过**，
  覆盖错密码、owner 建号、只读账号 PTT 禁用 / 信道页隐藏 / 双守候锁定、可发射账号仍无设置权。
- 尚未部署到 N1：本轮只在本机验证，部署时按 §3 流程升包（`deploy/n1-update.ps1`）。

## 5a. 上一轮（0.4.2）做了什么

**移除文字转语音与摩尔斯发送 + 左右滑动切页**

- 文字转语音全链路移除：三份页面（正式页/模拟器/演示页）的 PTT「文字」档、试听输入框/模板/按钮/JS，
  后端 `edge_tts` 导入、`tts_preview()`、`/api/tts` 路由与 `edge-tts` 依赖。
- 摩尔斯**发送**移除：PTT「电码」档、发码/侧音/试听 JS、设置页电码参数卡、
  `/api/morse` 与 `encode_text()`；删除三个发码/侧音专用测试脚本。
  **保留接收侧**：录音页摩尔斯解码、`/recordings/{name}/morse` 与解码算法；SSTV 的授权握手不受影响。
- 新增触摸左右滑动切换页签：左滑下一页、右滑上一页；方向过渡动画 + 地址栏锚点同步。
  阈值 60 px / 700 ms / 水平位移 > 垂直 ×1.3；滑块、PTT、按钮、链接、地图、tabbar、
  屏幕左右 24 px 起手不切页；发射中不响应。`activate(name,{slide})` 统一路由。
- 测试：Node 断言新增 10 条；`work/swipe_tabs_test.cjs`（Playwright 12/12）；Python 80/80。
- 部署：备份 `pre-0.4.2-n1-20261210-105431`，18 文件 SHA-256 全一致，
  `VERSION=0.4.2-n1 / GATEWAY=True/True / PTT=False / TAILSCALE=True`。
- Git：`7b6cab1` + `e1274b0` 已推送 main。

## 5b. 上一轮（0.4.1）做了什么

**试听电码音高跟随发射**

- 根因：试听用独立 oscillator 链、发射用 PCM 编码，两条路径参数变化时会漂移；提示写死 700 Hz。
- 试听改为 `morsePcmBytes(code)` + 共用 `morsePcmToBuffer()`，与发射/侧音逐样本一致。
- 测试：`node work/morse_preview_match_test.cjs`（6 项，含 bit-exact 逐样本对比）、
  侧音 9/9、发码 8/8、Node 断言新增 2 项、Python 80 项。
- 部署：18 文件 SHA-256 全一致，`VERSION=0.4.1-n1`，备份 `pre-0.4.1-n1-20261209-204215`。

## 5c. 上一轮（0.4.0）做了什么

**摩尔斯发射本地侧音**

- 开关「发射时本地侧音」默认开，存 `n7500.morseSidetone`；关闭只静音本地，不影响发射。
- `playMorseSidetone()` 把发给电台的同一份 PCM 用独立 playback context 播放，
  含 400 ms 头尾静音；`tx: active && held` 保证不开麦克风、不回灌。
- `stopMorseTransmit()` 统一停源；结束/失败/关开关都会停。
- 测试：`node work/morse_sidetone_test.cjs`（9 项）、Node 断言新增 4 项、Python 80 项。
- 部署：18 文件 SHA-256 全一致，`VERSION=0.4.0-n1`，备份 `pre-0.4.0-n1-20261209-203447`。

## 5d. 上一轮（0.3.9）做了什么

**电码音高 10 Hz 一档**

- `morsePitch` 滑杆 `step` 50 → 10，范围 400–1000 Hz 不变；对准 800/880 Hz 更方便。
- 测试：Node 断言新增 step="10"；Python 80 项。
- 部署：18 文件 SHA-256 全一致，`VERSION=0.3.9-n1`，备份 `pre-0.3.9-n1-20261209-200225`。

## 5e. 上一轮（0.3.8）做了什么

**修复摩尔斯/SSTV 发码被自己取消**

- 根因：发码时 `held=false`，服务端 `ptt:true` 被旧代码当杂散授权立即 `ptt_stop`。
- `expectingPttGrant` 在等待窗口内放行；授权后只键控电台（`tx: active && held`），不开麦克风。
- 窗口 2500→4000 ms；SSTV 也从固定 180 ms 改为同一握手。
- 测试：`node work/morse_tx_test.cjs`（8 项）、Python 80 项、Node 断言。
- 部署：18 文件 SHA-256 全一致，`VERSION=0.3.8-n1`，备份 `pre-0.3.8-n1-20261209-193323`。

## 5f. 上一轮（0.3.7）做了什么

**摩尔斯尾音与碎片过滤**

- 尾部孤立点（单点 + 词间隔 + 录音最后 0.35 s 内）判为 PTT 释放瞬态并丢弃。
- 短于 1.2 s 且只解出一个 E 的录音视为碎片，返回空串。
- 起因：15:29 那批是相邻两条录音（0.64 s + 5.46 s），碎片被单独解成 E，看起来像多了一个尾字母。
- 测试：Python 80 项，新增 2 项。

## 5g. 上一轮（0.3.6）做了什么

**摩尔斯解码重写 + 发码增强**

- 侧音不再写死 700 Hz：先找主音（300-1400 Hz），再在 ±40 Hz 上取 Goertzel 包络；点长用标记时长 2-聚类 + 间隔 25 分位估计。
- 码表 `W` 从 `.-` 改回 `.--`，模块级检测重复码。
- 边缘弱信号按音调能量（低于标记中位数 55%）丢弃，切掉截断尾巴。
- 发码：幅度 0.32→0.68；`ptt_start` 后轮询等确认（≤2.5 s）；末帧后延迟 260 ms 再 `ptt_stop`。
- 测试：`work/morse/synth_test.py`（21 组合成）、`test_radio.MorseDecoderTests`（3 项）、真实录音线上复核。

## 5h. 上一轮（0.3.5）做了什么

**日夜切换移入设置页**

- 删浮动 🌙 按钮与样式；「状态」→「设置」（data-tab 仍是 status）。
- 设置页顶部「界面显示」卡片 + 深色模式开关，`applyTheme()` 同步开关状态，选择存 `n7500-theme`。
- 登录页不再有主题按钮（跟随系统）。
- 测试：`node work/theme_switch_test.cjs` 8 项（浮动按钮已移除、页签文案、开关位置、切换与持久化、刷新保持、切回浅色）。

## 5i. 上一轮（0.3.4）做了什么

**修掉「结束音从不响、第二次起没有开始音」**

- 根因：`release()` 在松手瞬间就把本地 `active` 置 false，服务端 `ptt:false` 到达时 `wasActive` 已是 false，结束音判断 `!active && wasActive` 永远为假；同时 `pttCueOn` 卡在 true，把后续 start 全去重掉了。
- 修法：提示音不再看 `wasActive`，`ptt:true` → start、`ptt:false` → end，去重交给 `pttCue()` 内部状态机。
- 加固：`playPttCue()` 在 context 非 running 时 `resume()` + 120 ms 后再排音符（iOS 松手会切音频会话）。
- 回归：`node work/ptt_cue_volume_test.cjs` 13 项，含两轮真实时序与 suspend 场景。

## 5j. 上一轮（0.3.3）做了什么

**发射提示音 + 接收音量 200%**

- `playPttCue()` 现场合成双音；`pttCue()` 去重，只跟服务端确认走（`ptt:true` / `ptt:false` / `ptt_end`）。
- 独立 `cueGain`(0.22) 直连扬声器，不受接收音量与静音影响。
- 接收音量滑杆 0–200%，>100% 显示「增强」；`DynamicsCompressor` 限幅（−4 dB / 12:1）防削波。
- 测试：`node work/ptt_cue_volume_test.cjs`（11 项）、`node work/volume_live.cjs <CONTROL_TOKEN>`（线上 5 项）。

## 5k. 上一轮（0.3.2）做了什么

**网页后台释放麦克风与扬声器**：

- 「收听音频」卡片新增开关（默认开启，`localStorage` 键 `n7500.backgroundRelease`）。
- 页面 `hidden` 时：结束发射 → `discardPTTPreparation()` 停麦克风 track → 清 iPhone 直推节点 → 暂停 iOS 静音保活音频 → 关音频 WebSocket → `AudioContext.suspend()`。
- 页面可见时：`ensureAudioRunning()` + `connectAudio()` 自动恢复，无需刷新；诊断面板显示「后台已释放」。
- 关掉开关即恢复旧行为（后台继续收听）。
- 测试：`work/bg_release_test.cjs`（本地 15 项）、`work/bg_release_live.cjs`（线上 6 项，第一参数传 `CONTROL_TOKEN`）。

## 5l. 上一轮（0.3.0 → 0.3.1）做了什么

1. **0.3.0 首个发布包**：版本统一、`dist/` 产物、`deploy/make-release.sh`、`docs/INSTALL.md` + `docs/FEATURES.md`。
2. **文档术语统一**：全部说明改为「一台安卓设备」，不再区分手机 / N1 盒子。
3. **0.3.1 软件合并第一步（方案 A）**：网关应用内新增「服务端（本机）」卡片
   —— 状态灯 + 启动 / 停止 / 重启 / 查看日志 + 开机自启；新增 `BootReceiver` 开机拉起服务端与网关。

## 6. 已知问题与坑（务必先读）

1. **改 APK 签名必须卸载重装**：`INSTALL_FAILED_UPDATE_INCOMPATIBLE` 只能 `adb uninstall`，
   代价是应用内令牌全丢；重填令牌可从 `.env` 取 `GATEWAY_TOKEN`。
2. **主线程不能探测端口**：`new Socket()` 在 `onCreate` 抛 `NetworkOnMainThreadException`，
   被 `catch(Exception)` 吞掉后表现为"永远未运行"。状态探测必须放后台线程（`ServerControl` 已改）。
3. **自动化点击坐标**：设备截图 1920×1080，看图工具按 1080 宽显示 → 点击坐标要 ×1.78；
   可靠做法是 `uiautomator dump` 取 `bounds`。面板式 Android 一按 BACK 就退出。
4. **`su 0 sh` 会丢 PATH**：`pm` / `cmd package` 报 "Can't find service: package"，改用 `adb shell pm ...`；
   读 rootfs 用 `su -c "cat ..."`。
5. **GitHub push 依赖代理**：`~/.gitconfig` 有 `http.https://github.com.proxy=http://127.0.0.1:7890`；
   Clash 未启动时连不上。直连可用时可 `git -c "http.https://github.com.proxy=" push origin main`。
6. **固件限制**：无电池电压/电量（4 种编码探测均失败）；无 RF 扫频，频谱不可行。
7. **SSTV 接收**为业余级零交叉解码，弱信号有噪点；APRS 只解码音频内 AFSK，不做 iGate。

### 0.4.3 补充

- 会话存在服务端内存里：重启服务端后所有人需重新登录，这是刻意的（N1 单机、无持久会话需求）。
- 账号库删掉会让下一次启动用 `CONTROL_TOKEN` 重建一个 `admin` owner；**不要**在没有 `.env` 的情况下删它。
- 权限只在登录时写入会话快照；改权限后旧会话仍按旧快照运行，直到对方重新登录。
  停用 / 删除 / 改密例外——这三项会立即断掉会话，相当于强制刷新。

## 6a. 明确不可实现 / 不存在的能力（不要再尝试）

| 需求 | 结论 | 原因 |
| --- | --- | --- |
| iPhone Safari 真熄屏后按音量键/蓝牙翻页器触发 PTT | **不可** | 网页在真熄屏后被系统挂起；`/keytest` 只能看按键事件，无法唤醒网页 |
| 网页控制苹果系统音量、关联音量键调发射音量 | **不可** | Web Audio 无法写系统音量；网页音量只作用于播放链 |
| 关掉「对方听到的发射尾音」 | **不存在** | 起止提示音是网页本地 `cueGain → destination`，不进上行链，对方从来听不到；协议中也无 beep/roger/tail 字段 |
| 本机回听自己的讲话 | **当前没有** | 麦克风音频只上行；无侧音/回听链（摩尔斯侧音已随发送功能删除） |
| RF 扫频 / 频谱仪、电池电量 | **不可** | 固件不提供（4 种编码探测均失败） |
| 发射提示音单独关闭开关 | **目前没有** | 起止音共用 `playPttCue()`；如需可后加设置项，只停 end 音 |

## 6b. 仍在计划中、尚未操作

| 项 | 状态 | 触发条件 |
| --- | --- | --- |
| 文字转语音重新加回 | 未做（已删除，待重新接入） | 用户说「我需要再加回来」后未给具体规格；服务器需重新引入 `edge-tts` |
| 摩尔斯发射重新接入 | 未做（已删除，接收侧解码保留） | 用户要求恢复时按 `git show a6ccd5b` 反向恢复，注意 PTT 授权握手现只服务 SSTV |
| 发射结束音开关 | 未做（只讨论过方案） | 用户说「先不要动」；实现为设置页开关 + `localStorage` 持久化 |
| 真机现场验证 | 未做 | 真 iPhone Safari 左右滑动手感、iOS 边缘返回手势边界、真 RF 发射听感 |
| 断电重启验证开机自启顺序 | 未做 | 现场断电一次，确认 服务端 → 网关 顺序 |
| APK 与服务端完全合并 | 未做 | Kotlin 重写服务端（重、风险高）或 Chaquopy 内嵌 Python（包体 +40–60 MB） |
| SSTV 实收质量 / APRS 报文现场确认 | 未做 | 守候 144.640 MHz，用 APRS 页开关一键设置 |
| 0.4.3 部署到 N1 + 真机登录验证 | 未做 | 部署后先确认 `admin` + 原控制密钥能登录，改密，再建一个只读账号让手机实测 |
| 权限改动是否要即时踢线 | 暂缓 | 目前只对停用/删除/改密即时生效；若需要每次改权限都强制刷新，可加 `sessions.close_user()` |

## 7. 版本演进（摘要）

| 版本 | 主线 |
| --- | --- |
| 0.2.36–0.2.37 | 标题栏、信道名、录音筛选、软件接收音量、演示页 |
| 0.2.39 | 禁噪等级、APRS 地图、微信式三种发射模式 |
| 0.2.40 | 高德瓦片（Leaflet 自托管）、APRS 守候开关、摩尔斯发射 |
| 0.2.41–0.2.43 | SSTV 收发上线 → 变声（VCClient）上线又**整体移除** |
| 0.2.42–0.2.46 | 全页签滚动、面板归位、电码输入框修复、SSTV 引擎恢复、停止发射 |
| **0.3.0** | 首个完整发布包 + 安装/功能文档 + 术语统一 |
| **0.3.1** | 网关应用内管理服务端（启停 / 日志 / 开机自启） |
| **0.3.2** | 网页切后台自动释放麦克风与扬声器（可开关） |
| **0.3.3** | 发射起止提示音、接收音量 200% + 软限幅 |
| **0.3.4** | 修复提示音时序（结束音丢失 / 只响第一次） |
| **0.3.5** | 日夜切换移入「设置」页签 |
| **0.3.6** | 摩尔斯解码自适应音高与速率；提高发码强度、等授权再发 |
| **0.3.7** | 摩尔斯尾音与碎片过滤 |
| **0.3.8** | 修复发码握手：授权不再被当成杂散而取消 |
| **0.3.9** | 电码音高 10 Hz 一档 |
| **0.4.0** | 摩尔斯发射本地侧音（可开关） |
| **0.4.1** | 试听电码音高跟随发射（同一份 PCM） |
| **0.4.2** | 移除 TTS 与摩尔斯发送；新增触摸左右滑动切页 |
| **0.4.3** | 用户名 + 密码登录；按账号开关发射与电台设置权限 |

## 8. 建议的下一步

- 真机（手机）切 App 数分钟后返回，确认自动恢复收听；iOS 若只出画面没声音，点一下页面即可（自动播放策略）。
- 真机断电重启一次，确认「开机自启」按 服务端 → 网关 的顺序拉起（目前只验证了手动启停）。
- 现场验证 SSTV 实收质量与 APRS 报文（守候需在 144.640，可用 APRS 页开关一键设置）。
- 若继续"完全合并"：B) Kotlin 重写服务端（重、风险高）；C) Chaquopy 内嵌 Python（中等，包体 +40–60 MB）。

## 9. 常用命令速查

```bash
# 服务端（设备内；应用里点按钮等价）
su -c "sh /data/n7500-server/start.sh"
su -c "sh /data/n7500-server/stop.sh"
su -c "tail -n 50 /data/n7500-server/rootfs/opt/n7500/server.log"

# 部署与出包（PC）
./deploy/n1-update.ps1
ANDROID_HOME=C:/Android bash deploy/make-release.sh

# 回归
cd server && ../.venv-test/Scripts/python.exe -m unittest test_radio test_signal_monitor
cd server && node test_worklet.cjs
```

## 10. 交接原则（沿用）

- 先看 `README.md`、`CHANGELOG.md`、`VALIDATION.md` 和本文。
- 不提交 `work/`、APK/AAB、JKS/证书、`.env`、WAV、截图、临时脚本（`dist/` 的 APK 例外，已在 `.gitignore` 反忽略）。
- 不自动触发真实 RF 发射；真实发射只能由使用者按下 PTT。
- APRS/信令只做接收侧分析，不扩展为自动回传、自动改频。
- 改电台信道存储槽位前必须备份并明确确认。
