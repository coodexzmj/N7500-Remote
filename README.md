# N7500 Remote

把**一台安卓设备**同时变成蓝牙网关与私有电台服务器：它插着电台、跑着网页服务，其他设备（手机、电脑、平板）只需要浏览器，就能收听、控制与手动 PTT。

当前版本：**`0.5.16-n21`**（服务端/网页 `0.5.16-n21`，安卓 APK 仍为 `0.3.1-n1` / versionCode 9；另有 ESP32 机头 M1 固件与制作包位于 `firmware/esp32-head/`）。这是一个从原始 `0.1.0` 源码包继续开发、面向 N1 常驻部署的版本，不是直接连接 USB 电台的软件。

> **最新状态（2026-12-30）**：在 12-24 ~ 12-29 的移动端苹果风改造、VFO 旋钮（只写当前发射路）、SSTV 聊天气泡、APRS 改走电台内置 TNC（HtStation 方案）+ 写报文与距离方位、同账号 5 台在线与每账号登录超时、移动端首页可下拉、ESP32 机头 RJ-45 制作包与 Wokwi 仿真之上，12-30 新增 n18~n21：ESP32 机头精简状态快照（~1.5 KB、去重保活、补字段）、WS 连接标注与并发推送、PTT 网关租约 3 次重试与麦克风超时放宽到 2 秒。以上均已同步到本仓库；最新线上状态、接手步骤与经验教训见 [`docs/交接说明-2026-12-27.md`](docs/交接说明-2026-12-27.md)。下方功能列表与发布包说明为历史累计内容，个别版本细节以 `CHANGELOG.md` 和交接文档为准。

**文档入口**

- 最新交接与经验（2026-12-27）：[`docs/交接说明-2026-12-27.md`](docs/交接说明-2026-12-27.md)
- 安装方法：[`docs/INSTALL.md`](docs/INSTALL.md)
- 功能说明：[`docs/FEATURES.md`](docs/FEATURES.md)
- 部署细节：[`docs/N1-DEPLOYMENT.md`](docs/N1-DEPLOYMENT.md)
- 变更记录：[`CHANGELOG.md`](CHANGELOG.md)
- ESP32 机头制作包：[`firmware/esp32-head/README.md`](firmware/esp32-head/README.md)
- 验证记录：[`VALIDATION.md`](VALIDATION.md)

**发布包（`dist/`）**

| 文件 | 内容 |
| --- | --- |
| `n7500-remote-gateway-0.3.1-n1.apk` | 网关应用（含服务端启停），versionCode 9；0.3.2–0.4.1 未改动 APK |
| `n7500-server-0.4.2-n1.tar.gz` | 服务端源码包（server/ + deploy/ + docs/ + 文档） |
| `SHA256SUMS.txt` | 校验值，`sha256sum -c` 验证 |

重新出包：`bash deploy/make-release.sh`（需要 Android SDK；脚本会构建 APK、打包服务端并生成校验）。

## 工作方式

```text
N7500 电台
  │ Bluetooth SPP 控制 + SBC 音频
  ▼
安卓设备（一台机器，常驻电台旁，保持供电）
├─ 网关应用（APK）：蓝牙链路、PTT 授权
└─ 服务端服务（Python）：鉴权、解码、录音、网页、WSS 分发、Tailscale
  │ HTTPS / WSS（局域网或 Tailscale）
  ▼
手机 / 电脑 / 平板：浏览器
```

关键点：

- **全部软件都在这台安卓设备上**：网关应用与服务端通过 `127.0.0.1:8081` 通信，不依赖局域网。
- 网关应用内直接管理服务端：启动 / 停止 / 重启 / 看日志 / 开机自启，不需要命令行。
- 其他设备**不需要安装 App**，浏览器打开这台安卓设备的地址即可。
- 设备需保持供电、关闭电池优化，网关应用常驻前台服务、服务端常驻启动。
- Tailscale 默认用于私有 Tailnet 内的 Serve；当前线上已显式启用 Funnel（`https://n7500-n1.tail7f8d52.ts.net`，仅映射 HTTPS Web 入口），需配合强密码、登录限流与 HTTPS；关闭 Funnel 后仅 Tailnet 内可访问。

## 已实现功能

- N7500 蓝牙 SPP 协议控制、状态回读、信道切换、频率写入前的原始数据备份和写后读回确认。
- 32 个存储信道、信道名称、收发频率、亚音/带宽等原始配置保留；频率、功率、收发亚音和信道名可在同一张信道卡中组合写入，信道名按电台 GB18030/10 字节限制写入并读回验证；网页侧也按 GB18030 估算 10 字节，本机页不依赖 TextEncoder。
- 支持原版 HT 语义的固件双守候：Live Radio 同时显示 A/B 两条信道，每条包含信道名、RX/TX 频率、场强与信道选择；PTT 通过 A/B 单选切换固件 selected VFO，A/B 槽位独立写入且互不牵连；开启/关闭双守保留当前选择并清扫描，网页不模拟 A/B 扫描。双守候关闭时可点击 A/B 卡片切换当前单守线路，两条线路配置保持不变，PTT 主发射随所选线路联动（固件工作信道未跟随时自动重同步一次），当前线路显示实时接收场强，备用线路灰色；接收侧由固件上报的接收状态与 `rx_side` 共同判断，只有真正接收的一路显示场强并高亮；A/B 配置成同一信道时明确提示无法区分。
- 双守候与信道页的下拉选择会保留操作者的临时选择，不会被状态刷新拉回当前信道；写入成功或服务端槽位实际变化后再同步显示。远程页与 N1 本机页均适用。
- 服务端提供独立的 `/local-webview` 本机操作页面；网关应用主页面有“打开操控台”按钮（苹果风格分组菜单），使用本机回环地址与既有登录会话，兼容 WebView/Chromium 52，并保留本地麦克风 PTT；拒绝麦克风后仍可收听和查看状态。
- 「房间」页签接入 HT 官方云端房间（协议复用已逆向的 `com.benshikj.ht` 2.9.2.1：TLS gRPC 控制面 + UDP RTP/Opus 48 kHz 语音面）。用 HT 账号登录后进入**微信式会话列表**：右上角「+」搜索房间（或直接填房间 ID/口令）加入，**加入新房间不会退出旧房间**，多个房间同时收消息；每行显示房间名、最后一条消息预览、时间和绿色未读数。点进任一会话即可收发语音与文字，`⋯` 菜单可静音该房间（不再累计未读）或退出房间；只有当前打开的会话会播放语音与发射，其余房间保持在线待收。「在线成员」按钮按需拉取成员与台长标记，页面显示房间语音码率和「谁在讲话」。进入房间后还有**房间文字**：整块界面按微信聊天排版（居中标题、成员头像墙、左右气泡、时间分组），底部微信式输入栏发消息（官方 `IM` 流，按官方 App 的 `AFSK`/BSS 包收发，手机 HT 与网页可以互看文字，只走文字、不落盘），左侧麦克风按钮可切到「按住 说话」直接对着房间发射。账号密码只存在 N1 内存，`data/htroom.json` 只记账号名与上次房间（0600）；房间语音并入现有播放链路，房间 PTT 复用现有麦克风采集。
- 发射音频为麦克风原声直出（经 6.5 kHz 低通后进入 TX 工作线程）；本地变声与 VCClient 变声在 0.2.43 已整体移除，上行链路不再有任何变声处理。
- iPhone 网页进入并取得发射许可后会自动完成麦克风、音频会话和 PCM 工作线程预热；正常松开 PTT 后保留准备状态，页面隐藏或断线时释放，降低下一次按下的等待时间。
- 控制连接建立后接收保持常开；Live Radio 可静音本机扬声器，静音期间场强、录音状态和多人接收继续更新。
- 接收 SBC 音频在 N1 解码为 32 kHz PCM，再提供浏览器 PCM 或 16 kHz G.711 mu-law 低带宽播放。
- 浏览器工作线程中的自适应抖动缓冲、积压追赶、短突发播放和音频状态诊断；预缓冲目标会随断流上升并在稳定播放 2 秒后回落，每段发射结束复位，追赶积压时不中断播放。
- 多人同时收听；同一时间只允许一个浏览器持有 PTT，断线或静默超时会自动释放。
- 接收和发射分开录音，每段最长约 5 分钟；录音页按本机日期分组，以单页聊天室左收右发气泡展示。每次进入自动定位到最新录音，首屏显示最近 30 条，向上每次最多加载 20 条更早录音；仅在接收或发射结束后刷新；气泡默认不加载音频文件，点击播放时才加载对应录音。每条右侧三点菜单集中提供“语音转文字 / 摩尔斯解码 / 下载 WAV”，进入录音页不自动批量转写，也不自动下载 WAV；1 秒以下录音不显示。新录音会记录来源线路与信道名，双守候来源变化时自动分段，旧录音显示“来源未记录”；录音以 Ogg/Opus（16 kHz、24 kbps）存储，约 3.2 kB/s，「下载 WAV」时才临时转码；默认录音目录总量 200 MB、最多 2000 段，超额优先清理旧文件。
- 录音页支持离线语音转文字：优先使用 N1 本地 SenseVoice 中文识别，Vosk 保留为回退；模型可在首次进入录音页后后台预热，识别结果缓存并在同一录音上直接复用；录音转写只由气泡三点菜单手动触发，不自动批量转写，也不自动下载 WAV。
- 新增独立的 APRS / 信令识别页签：只分析已经收到的接收音频，支持 APRS 1200 baud（Bell 202 AFSK、NRZI、HDLC、AX.25）CRC 校验、来源/目标/路径/位置/消息解析、DTMF 双音拨号和标准 CTCSS 亚音。识别结果标注 A/B 路与信道名称，保留最近 80 条历史并可清空；分析在有限后台队列中执行，不打开 PTT、不写电台设置，也不阻塞播放、录音、静音或语音识别。初版不支持 9600 baud APRS、DCS 或数字集群信令，真实空中信号效果仍需现场确认。
  APRS 另有独立监听频率输入与开关，可单独指定 APRS 接收频率；该功能只做接收侧分析和频率设置，不自动发信标、不自动回传。
- 信道与频率独立成页；网页可选择非当前、非发射中的信道，将其从电台存储中删除：写入空信道块后回读频率与名称确认为空；删除前自动备份原始信道块，槽位不前后移动，空槽位在页面中显示为“空信道（可写入）”。
- 控制台访问密钥可在网关应用中查看和修改，并持久化到设备的 `.env`。
- 发射工具区目前只有语音直出与 SSTV 图像；文字转语音、摩尔斯发射与本机试听均已移除，待重新接入。录音页的摩尔斯解码属于接收侧分析，继续保留。
- 现有部署中发射许可已开启，可在 APK 中查看、关闭或重新开启；源码新建实例的发射许可缺省仍为关闭。网页不会自动发射，真实发射仍只由使用者本人按下 PTT 触发。
- 网页与网关应用均可查看 Tailscale 在线、Serve 与地址状态，并可打开登录页或启用 Serve；两端复用同一套 N1 管理接口。
- Apple 设计规范驱动的单页网页：控制页集中 Live Radio 与 PTT，信道与频率、APRS/信令独立页签，录音页使用聊天室时间线，状态页集中系统状态；登录页仅保留必要输入；支持手动日/夜切换并本地保存，PTT 待机为红色、发射中为绿色，键盘页签切换和减少动态效果保留。
- 手机可在内容区左右滑动切换相邻页签（左滑下一页、右滑上一页），带方向过渡动画并同步地址栏锚点；滑块、PTT、链接、地图和屏幕边缘不触发滑动，发射中禁用。

## 明确边界

- 不支持同时让多个浏览器 PTT，也不支持多台电台同时接入。
- 网关应用在本机使用 `ws://127.0.0.1:8081/gateway`，流量只走本机回环；其他地址只接受 `wss://.../gateway`。远程网页仍使用 Tailscale Serve 提供的 HTTPS 地址。
- `http://<设备局域网地址>:8081` 可作为局域网控制和收听入口，但 iPhone / Safari 通常不允许这种非安全地址使用麦克风。需要网页发射时必须使用 HTTPS/Tailscale 地址，或在本机 `localhost` 调试。
- 删除设备信道会改写该电台存储槽位，并生成原始信道备份；操作不可在网页撤销，恢复需使用备份或电台写入工具。
- 网关密钥和控制台密钥都为 **6～32 位可打印字符**，不能包含空白或换行。
- Tailscale Serve 是默认远程方式；Funnel 仅在需要公网访问时显式开启（当前线上已开启 HTTPS Funnel），**不要直接映射公网端口**。

## 快速安装

完整步骤见 [`docs/INSTALL.md`](docs/INSTALL.md)；系统服务与排错细节见 [`docs/N1-DEPLOYMENT.md`](docs/N1-DEPLOYMENT.md)。

### 1. 服务端（同一台安卓设备上）

要求 Linux ARM64/amd64、Python 3.10 以上。N1 建议使用 Python 3.12 虚拟环境：

```bash
git clone https://github.com/coodexzmj/N7500-Remote.git /tmp/N7500-Remote
sudo install -d -o "$USER" -g "$(id -gn)" /opt/n7500
sudo -u "$USER" rsync -a --exclude data/ --exclude .venv/ --exclude .env /tmp/N7500-Remote/server/ /opt/n7500/
if [ ! -f /opt/n7500/.env ]; then
  sudo install -o "$USER" -g "$(id -gn)" -m 0600 /tmp/N7500-Remote/.env.example /opt/n7500/.env
fi
cd /opt/n7500
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# 编辑 /opt/n7500/.env：设置 PORT、LAN_URL、网关/控制台密钥和 Tailscale 路径
```

房间功能需要 `grpcio` / `protobuf` / `msgpack`（已在 `requirements.txt` 里）。安卓设备的 chroot 内 pip 常常取不到 aarch64 版本，可以在一台能上网的机器上先下好再离线装：

```bash
pip download --only-binary=:all: --platform manylinux2014_aarch64   --python-version 310 --implementation cp --no-deps -d wheels grpcio protobuf msgpack
adb push wheels /data/local/tmp/wheels
su 0 chroot /data/n7500-server/rootfs /bin/sh -c   'cp -r /data/local/tmp/wheels /tmp/wheels && /opt/n7500/venv/bin/pip install --no-index --find-links=/tmp/wheels grpcio protobuf msgpack'
```

房间的登录态只保存在内存里，重启服务需要重新登录；`data/htroom.json` 只记账号名和上次房间。

至少替换 `.env.example` 中的两个密钥占位符。两个密钥允许相同，但服务会拒绝仍以 `REPLACE_` 开头的占位值。

```bash
set -a
. ./.env
set +a
.venv/bin/python app.py
```

局域网打开 `http://<设备局域网地址>:8081`。首次登录用用户名 `admin` 加上你填写的 `CONTROL_TOKEN` 作为密码；
登录后在「设置 → 当前账号」里改密，再到「账号与权限」给家人或朋友建号。

### 2. Tailscale 私有远程入口

1. 在 N1 安装并保持 `tailscaled` 运行。
2. 在 `.env` 中把 `TAILSCALE_BIN`、`TAILSCALE_SOCKET` 指向实际路径。
3. 在安卓 APK 的“Tailscale”模块中发起登录并完成授权。
4. 点击启用 Serve。默认目标由 `TAILSCALE_SERVE_TARGET=http://127.0.0.1:8081` 控制。
5. 在手机和电脑安装 Tailscale 并登录同一个 Tailnet，使用 N1 的 `https://<主机名>.<Tailnet 域名>` 打开。

手动核对 Serve 时，等价命令是：

```bash
tailscale serve --bg --https=443 --yes http://127.0.0.1:8081
```

不要使用 `tailscale funnel`。

### 3. 网关应用

要求 JDK 17、Android SDK 35 和一台支持蓝牙 SPP 的安卓手机。

```bash
cd android
./gradlew assembleDebug
```

Windows 使用 `gradlew.bat assembleDebug`。调试 APK 输出在 `android/app/build/outputs/apk/debug/`，仓库不提交 APK。

安装后：

1. 在系统设置中配对 N7500，并退出 HT 等已经占用蓝牙电台的应用。
2. N1 上的网关填写 `ws://127.0.0.1:8081/gateway` 和 `GATEWAY_TOKEN`；在其他设备运行网关时才使用 `wss://<N1 Tailscale 域名>/gateway`。
3. 选择已配对电台，授予蓝牙和通知权限，启动前台网关。
4. 保持手机供电，并在系统电池设置中允许其后台常驻。

### 4. 首次验证顺序

1. 先验证 N1 页面在线、安卓网关已连接、电台状态可读；此阶段不要按下 PTT。需要只读验证时，可先从安卓 APK 关闭发射许可。
2. 验证接收音频和录音。接收正常后再测试断开、重连和多人收听。
3. 在安卓 APK 中手动开启真实发射许可并完成确认。
4. 只有确认频率、天线、功率和执照要求后，才由本人手动按下 PTT。
5. 发射结束、断线和超时都必须释放 PTT。

## 更换网络环境时

- N1 的局域网地址通常由路由器 DHCP 分配，换路由器、换网段或路由器恢复出厂后，`192.168.x.x` 地址可能变化；以 N1 设置页或路由器后台显示的新地址为准。
- Tailscale 设备名和 `*.ts.net` 域名通常保持不变，只要 N1 仍登录同一个 Tailnet；换网后重点检查 Tailscale 是否显示在线、Serve 是否仍开启。
- 同时检查 N1 网页服务、安卓网关是否重新连到 `ws://127.0.0.1:8081/gateway`，以及电台蓝牙是否在线。
- 换 Wi-Fi、换运营商或换路由器一般不需要修改电台信道频率；只有频道规划变化时才改频率。
- 局域网入口若变化，可重新打开 N1 新地址；远程入口优先继续使用原 Tailscale 域名。

## 主要配置

| 键 | 说明 |
| --- | --- |
| `PORT` | N1 原生服务端口，示例为 `8081`；Docker 配置强制为 `8080`。 |
| `LAN_URL` | 页面展示的局域网入口，填自己的 N1 地址。 |
| `SECURE_COOKIE` | 纯 HTTP 内网使用 `false`；所有入口都走 HTTPS/Tailscale 时建议 `true`。 |
| `GATEWAY_TOKEN` | 安卓网关密钥，6～32 位，无空白。 |
| `CONTROL_TOKEN` | 引导用的 owner 初始密码，6～32 位，无空白；首次启动写入账号库后即可在网页改密。 |
| `OWNER_USER` | 可选，首次启动建 owner 时使用的用户名，默认 `admin`。 |
| `OWNER_PASSWORD` | 可选，首次启动建 owner 时使用的密码，缺省回落到 `CONTROL_TOKEN`。 |
| `TX_ENABLED` | 真实发射许可，源码新建实例缺省为 `false`；当前 N1 部署已设为 `true`，可在安卓 APK 中查看、关闭或重新开启，网页仍只由本人手动按下 PTT。 |
| `DATA_DIR` | 录音、信道偏好、频率备份和语音识别缓存目录。 |
| `ASR_ENGINE` | 语音识别引擎：`auto` 优先 SenseVoice、缺失时回退 Vosk；也可强制 `sensevoice` 或 `vosk`。 |
| `SENSEVOICE_MODEL_PATH` | 可选 SenseVoice 模型目录；留空时在 `DATA_DIR/sensevoice` 下自动查找。 |
| `SENSEVOICE_THREADS` | SenseVoice 线程数，默认 `3`，范围 1～4；4 线程会占满 N1 四核。 |
| `SENSEVOICE_LANGUAGE` | 默认 `zh`，生产不建议改成自动语种。 |
| `VOSK_MODEL_PATH` | 可选 Vosk 回退模型目录；留空时在 `DATA_DIR/vosk` 下自动查找。 |
| `ENV_FILE` | 安卓 APK 修改控制台密钥和发射许可时写入的配置文件。 |
| `TAILSCALE_BIN` | Tailscale CLI 路径。 |
| `TAILSCALE_SOCKET` | `tailscaled` Unix socket 路径。 |
| `TAILSCALE_HOSTNAME` | 登录 Tailnet 时使用的设备名。 |
| `TAILSCALE_SERVE_TARGET` | Serve 反向代理目标，N1 原生部署默认示例为 `http://127.0.0.1:8081`。 |

如果使用仓库提供的 N1 定制启动脚本，它可能只显式传入固定变量；需要修改启动脚本后，新增的语音识别环境变量才会生效。未配置时采用 `auto / 3 线程 / zh` 的安全默认值。

## 安全设计

- 控制台登录使用 HttpOnly、SameSite=Strict 的随机会话 Cookie；修改设置要求同源请求和明确确认。
- 安卓网关使用 Bearer 密钥，服务端以常量时间摘要比较。
- 录音和设置接口要求控制台登录；录音文件名不可用于目录穿越。
- 服务端只调用固定的 Tailscale 命令，不接收任意 shell 命令。
- 真实密钥不应写入仓库、Issue、日志或截图。公开部署前请轮换曾经暴露过的密钥。
- 远程访问优先使用 Tailscale 私有网络；不要用路由器端口映射代替。

更多说明见 [SECURITY.md](SECURITY.md)。

## 验证状态

本发布前的本机与 N1 实机回归结果：

- Python 3.13（含 audioop-lts）：`0.2.36-n1` 的 `64/64` + 信令 `11/11` 自动测试通过；Node 检查与 Playwright 390×844 渲染复核通过；N1 经 `deploy/n1-update.ps1` 部署并回读 `0.2.36-n1`，网关 connected / ready，地区元数据写入并持久化。
- Python 3.12：`56/56` 项自动测试通过；Node 页面/音频工作线程检查通过；Python 语法编译通过。
- 已实测 N1 登录和 `/api/system`（历史版本还测过 `/api/morse`、`/api/tts`，现接口已移除）。服务端与网页版本为 `0.2.28-n1`；网关 connected / ready，Tailscale online 且 Serve 开启，`ptt_active=false`。
- 网页最终文件 SHA-256 为 `068ED2BEFEE685AF76B0667AC82C6B0546AB48BE57949B01612F28F4ECDCCE6E`；本机 WebView 页为 `D55CFB6283518301AEA5B5C93B8F53A2BF149F6029E8CA5DC63E89294F4BC7CC`。
- 安卓 APK `0.2.5-n1` / versionCode 7 已构建、签名并在 N1 覆盖安装；主页面“打开操控台”、苹果风格分组菜单、发射许可和密钥管理已完成检查。
- 390×844 手机与桌面浏览器已复验五页签单行自适应、信道页一屏显示、录音页默认不加载 WAV、三点菜单、Live Radio 与远程讲话模块对齐；拒绝麦克风后 APK 仍可进入只读控制台。
- 摩尔斯发射、试听与文字转语音已移除，接收侧摩尔斯解码保留。真实空中变声音色、双守候接收、APRS 弱信号和 iPhone PTT 手感仍由使用者现场确认。
- 设备信道删除已通过自动测试和非破坏性冒烟检查；没有删除任何真实有频信道，因此“真实信道删除”仍应视为需要明确确认的现场操作。

尚未把以下情况写成“全部通过”：

- N1 上 Python 3.10 的“大块聚合突发”历史专项仍需在后续完整硬件回归中重跑。
- 非本地 Wi-Fi 的 iPhone 端到端接收、真实双守候来信号路识别和真实变声效果仍需人工闭环。
- APRS 9600 baud、DCS 和数字集群信令不在当前支持范围。

详细记录见 [VALIDATION.md](VALIDATION.md)，交接与后续变更流程见 [docs/HANDOFF.md](docs/HANDOFF.md)。

## 来源、提供者与修改

- 原始基础版本：`N7500 Remote 0.1.0 source-and-server` 源码包。
- 原始包 SHA-256：`1C1A9DDAB37CB7C9D0B9F35B0B4EE2BA64E1B2C1657D8C425549FD3A0532A992`。
- 原始源码包由 **BI4AOO** 提供。
- **BI4BYF / coodexzmj** 仅在此基础上进行后续修改，并非原始包作者。
- 后续修改包括：N1 适配、Tailscale 集成、网页与 Apple 风格界面、密钥与发射安全设置、音频链路改造。
- BI4BYF 的私有阶段工程 `N7500Link` 仅作为研发演进背景，不公开其私有资料，也不改变其仓库可见性。

完整来源、第三方组件和修改记录见 [ATTRIBUTION.md](ATTRIBUTION.md) 与 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。

## 许可证

本仓库以 [Apache License 2.0](LICENSE) 发布。第三方组件继续遵循各自许可证。
