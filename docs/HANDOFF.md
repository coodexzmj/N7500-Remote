# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.27-n1`（服务端/网页 `0.2.27-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.27-n1` 部署，网页服务运行中；局域网与 Tailscale 远程页 `/` 均返回 200，`/api/system` 回读版本为 `0.2.27-n1`。
- 本版把 APRS 1200 baud、DTMF、标准 CTCSS、来源标注、识别历史和新增页签合并为一次测试、一次 N1 部署，没有拆成多个小版本上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装；本轮只覆盖 N1 的 `app.py`、新增 `signal_monitor.py`、`requirements.txt` 和远程页 `static/index.html`，不覆盖 `static/local-webview.html`。
- 蓝牙网关复验 connected / ready；Tailscale online 并保留 Serve。本轮只重启 N1 网页服务，未 force-stop APK，未重启 tailscaled，未触发真实 RF 发射。
- 自动回归：Python `66/66` 通过，Node 音频/页面检查通过，Python 语法编译通过；N1 Python 3.10/AArch64 识别专项 `11/11` 通过。
- 本轮只验证合成 APRS/DTMF/CTCSS 信号、页面和只读边界；真实空中的灵敏度、弱信号误报率、多路径和拥挤信道表现仍需现场人工确认。

## 0.2.27-n1 本版要点

### APRS / 信令识别

- `server/signal_monitor.py` 对接收 PCM 运行只读分析，不打开 PTT、不写电台设置，也不调用蓝牙协议写命令。
- APRS 支持 1200 baud Bell 202 AFSK、NRZI、HDLC 去比特填充和 AX.25；只有 CRC-16/X.25 校验通过的报文才进入识别结果。
- 可显示来源呼号、目标地址、转发路径、非压缩位置、APRS 消息和原始 AX.25 报文。
- DTMF 识别标准行/列双音，并将连续按键合并为数字序列；标准 CTCSS 支持 67.0～254.1 Hz，仅作辅助判断，不读取或修改电台亚音设置。
- 每条结果标注 A/B 接收路、信道编号和信道名称；历史最多保留 80 条，页面快照同步最近 24 条，并可通过 `monitor_clear` 清空。
- 初版不支持 9600 baud APRS、DCS 或数字集群信令；不得把相似波形或未校验数据展示为有效 APRS。

### 性能与边界

- 分析在单独的后台线程执行，队列最多 4 段、累计最多 12 秒接收音频；队列满时丢弃最旧分析任务并同步回收忙碌计数，页面“正在分析”计数保持准确。
- 接收路径只做入队，不等待分析完成，因此不能阻塞播放、录音、静音、语音识别或 WebSocket 广播。
- 清空历史使用代际标记作废旧任务；已在队列中的旧结果不会在清空后重新出现。
- 识别器只消费已经解码的接收 PCM，不改变双守候、PTT 所有权、WSS 鉴权、蓝牙 SPP、录音保留或 Tailscale 联通逻辑。

### 页面

- 新增“APRS/信令”页签，与控制、信道与频率、录音、状态组成五页签；手机宽度下保持一行自适应。
- 页面显示最新 APRS、DTMF、CTCSS、A/B 接收信道和识别历史；具体视觉细节不展开。
- N1 已安装并验证 `numpy==1.26.4`。未安装时分析器会报告不可用，但不应影响主接收与控制链路。

## 0.2.26-n1 语音识别升级（历史）

### 识别引擎与准确率

- `server/transcribe.py` 现在优先使用 SenseVoice，Vosk 仅作为模型缺失时的回退；旧 Vosk 缓存不会与 SenseVoice 结果混用。
- 生产固定 `language=zh`、`use_itn=True`。不要改回自动语种：已知短发射片段曾误判成韩文；固定中文的参数对比没有降低已知呼号和字母数字结果。
- 超过 28 秒的录音会在相对安静位置分段识别并拼接，降低整段一次性解码带来的长阻塞；这仍是离线录音转写，不是逐字实时字幕。
- `requirements.txt` 增加 `sherpa-onnx==2.0.2`。正式模型不在仓库中，N1 模型路径见下方部署信息。

### 速度与资源

- SenseVoice 默认 3 线程。实测同一段约 8.2 秒录音：1/2/3/4 线程分别约 `12.489 / 6.719 / 5.019 / 4.259` 秒；3 线程兼顾速度与 N1 剩余 CPU，4 线程会占满四核。
- `/recordings` 请求会触发后台模型预热，不阻塞录音列表返回；首次点击转写通常已可复用已加载模型。
- 识别结果写入 `data/transcripts/`，缓存带引擎名。同一录音再次转写直接返回缓存，生产实测约 0.016 秒。
- 进入录音页后，仅顺序准备最近 2 条、30 秒以内的录音；不下载 WAV、不并发抢占 N1，离开录音页后不再启动新的后台任务。长录音仍手动转写。
- 页面自动转写失败时会恢复“转文字”按钮，不会永久停在“准备文字…”；成功完成后按钮恢复为“复制文字”。

## 0.2.25-n1 单守 A/B 与录音来源（历史）

### 单守 A/B 切换

- 固件仍遵循原版 HT 语义：`doubleChannel=0` 表示关闭双守，固件只用 A 槽作为当前守候槽；没有独立的“单守 B”状态。
- 服务端状态新增 `single_watch_side`，表示网页逻辑上当前使用 A 或 B。
- 双守关闭时，点击 A/B 卡片发送 `select_single_watch`。选择 B 时，服务端交换固件 A/B 槽位，让逻辑 B 信道进入固件当前 A 槽；切回 A 时再次交换恢复逻辑 A/B 顺序。
- 交换前后都会读取并保留两条线路的信道配置；不在网页模拟 A/B 扫描，不改变双守固件语义。
- 双守开启时 A/B 卡片为淡蓝色；双守关闭时当前线路可用，另一路灰色。当前线路显示实时接收场强，备用线路不显示接收场强。
- 从单守 B 开启双守时，服务端会先归一化 A/B 槽位，并保持当前线路选择。

### 录音来源

- `server/audio.py` 的录音器在收到带来源的 PCM 时写 `<录音名>.wav.json` sidecar。
- sidecar 内容包含 `side`、`channel_id`、`channel_name`，例如 `A · 中继A`。
- 发射录音标注 `TX`；接收录音在双守候时按固件接收状态与 A/B 槽位判断 `A`、`B`、`A/B` 或未知；单守使用 `single_watch_side`。
- 来源变化时自动关闭当前 WAV 并开新文件，避免 A/B 混在同一段录音里。
- 超额清理 WAV 时同步删除对应 `.wav.json`。
- `/recordings` 返回 `source`；前端显示 A/B 接收信道名或“发射 · 信道名”，旧录音显示“来源未记录”。

### 信道与频率下拉

- 0.2.25 修复了“信道与频率无法下拉选择”的问题：前端渲染曾引用不存在的 `mainChannel` 变量，导致 `render()` 抛错、下拉没有被填充。
- 现在使用服务端状态中的 `s.active_channel` 初始化；切换下拉后立即调用 `fillChannel()` 刷新频率等编辑字段。
- 本地浏览器复验：下拉可打开、可选第 2 信道、`#rx` 立即变为对应频率、页面无脚本错误。

### 界面与操作

- Live Radio 顶部状态栏两行自适应，`Live Radio / 待机` 并入状态栏。
- A/B 卡片紧凑化；双守开启时淡蓝色，双守关闭时当前线路可用、另一路灰色。
- 信道与频率页手机一屏化，不出现上下滑动。
- Live Radio 底部的 `N1 内网服务器`、`网页服务 0.2.24-n1`、`接收常开 · 静音不影响录音` 三行已移除。
- 录音列表显示录音来源；1 秒以下录音继续不显示，气泡仍保持懒加载。

## 0.2.27-n1 验证结果

本机回归与 N1 实机冒烟结果：

```text
PASS: Python 66/66 in 9.162s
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

- 合成测试覆盖 Bell 202 AFSK、NRZI、HDLC、AX.25 地址、CRC-16/X.25、位置与消息解析；损坏 CRC 不会产生报文。
- DTMF 与 CTCSS 使用已知双音/标准单音生成样本；白噪声回归确认不会输出 APRS 或 DTMF 事件。
- 390 px 与 320 px 临时移动预览检查通过：五个页签一行、来源卡片和历史列表无横向溢出。
- 真实 APRS、DTMF、CTCSS 空中信号尚未人工闭环；本版不宣称覆盖 9600 baud APRS、DCS 或数字集群信令。

## 0.2.26-n1 验证结果（历史）

本机回归与 N1 实机冒烟结果：

```text
PASS: Python 54/54 in 8.732s
PASS: Node worklet, page syntax, transcription controls and automatic recent preparation
PASS: Python syntax compilation
PASS: N1 login and LAN root return HTTP 200
PASS: Tailscale Serve root returns HTTP 200
PASS: N1 /api/system reports 0.2.26-n1
PASS: N1 gateway connected and ready; Tailscale online
PASS: N1 known sample first run 5.103s and cached run 0.016s with identical text
```

- 线程与生产基准、参数对比、60 秒录音结果详见 `VALIDATION.md` 的 `0.2.26` 章节。
- N1 正式冒烟使用临时复制的已知样本，未清空真实录音，未调用 PTT；临时 WAV 和对应转写缓存已在测试后删除。
- 本次只验证录音转写链路，没有宣称实时字幕、长录音即时完成或真实无线电语音全部准确。
## 0.2.25-n1 验证结果（历史）

本机自动回归：

```powershell
cd server
$env:PYTHONIOENCODING='utf-8'
python -m py_compile app.py protocol.py audio.py streaming.py tailscale_manager.py transcribe.py test_radio.py
python -m unittest -v test_radio.py
node test_worklet.cjs
```

结果：

- Python 3.12：`53/53` 通过。
- Node：自然音色、TX-only 边界、iPhone PTT 预热生命周期、原版 HT 双守候界面、单守 A/B 卡片切换、录音来源标注、信道下拉修复、日/夜切换、PTT 状态色、语音转文字控件、录音懒加载和页面语法检查通过。
- Python 语法编译通过。
- N1 冒烟：局域网与 Tailscale 远程页 200；`/api/system` 版本 `0.2.25-n1`；网关 connected / ready；Tailscale online；未触发真实 RF 发射。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 首次部署备份：`/data/n7500-server/backups/pre-0.2.27-n1-20261206-172331`
- 队列计数修正前识别器备份：`/data/n7500-server/backups/pre-0.2.27-n1-hotfix-20261206-173939/signal_monitor.py`
- 最新备份内容：`app.py`、`requirements.txt`、`static/index.html` 和 `SHA256SUMS`。
- 本轮覆盖：`app.py`、新增 `signal_monitor.py`、`requirements.txt`、`static/index.html`。
- 不覆盖：`static/local-webview.html`。本机 WebView 页保持现状，未同步远程页的 APRS/信令页签。
- 服务 venv 已安装并验证 `numpy==1.26.4`（CPython 3.10 AArch64）。
- 0.2.26 的 `sherpa-onnx==2.0.2` 与 SenseVoice/Vosk 模型路径保持不变，可继续使用。
- N1 当前启动脚本用固定环境启动，默认 `ASR_ENGINE=auto`、`SENSEVOICE_THREADS=3`、`SENSEVOICE_LANGUAGE=zh`；如果以后要让 `.env` 可调这些变量，必须同步修改 `/data/n7500-server/start.sh` 的显式传递。
- 部署只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`。

## 回滚方式

如需从 `0.2.27-n1` 回到 `0.2.26-n1` 运行状态，先复制最新备份中的同名文件覆盖服务目录，再删除新增的 `signal_monitor.py`；旧版 `app.py` 不导入该模块，残留文件虽不一定加载，但会干扰文件一致性核对。

```text
/data/n7500-server/backups/pre-0.2.27-n1-20261206-172331/app.py
/data/n7500-server/backups/pre-0.2.27-n1-20261206-172331/requirements.txt
/data/n7500-server/backups/pre-0.2.27-n1-20261206-172331/static/index.html
/data/n7500-server/rootfs/opt/n7500/app/server/signal_monitor.py  # 删除
```

回滚后只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`，再检查 `/api/system` 版本、五页签页面、网关和 Tailscale。`numpy` 可以保留，不需要卸载；不要覆盖 `static/local-webview.html`，不要卸载或重装 APK，不要重启 tailscaled。

如需继续回到更早的 `0.2.25-n1`，再使用 `/data/n7500-server/backups/pre-0.2.26-n1-20261206-153402` 中的备份并按上一版交接说明恢复。

## 后续变更流程

小版本不需要机械重复完整大版本流程，但生产底线仍需保留。按影响面分级：

1. **仅文案 / 字体 / 样式调整**
   - 多个同类需求合并到同一个小版本。
   - 本地完成改动后做页面加载和界面检查；发布前仍跑一次自动回归（总耗时约 10 秒）。
   - 不重建 APK；只部署网页文件，部署前备份、部署后做页面与 `/api/system` 冒烟检查。

2. **网页功能 / 音频图 / 录音页行为调整**
   - 合并多个需求为一个小版本，一次性修改、测试、提交和部署。
   - 必须跑 Python 全量回归、Node 页面/音频图检查和真实浏览器页面检查。
   - 涉及录音或音频时，在 N1 实机复验对应页面和网络加载行为。

3. **服务端协议、鉴权、蓝牙 SPP、PTT 所有权或 APK 调整**
   - 不与其它需求混在同一个版本。
   - 使用完整测试、实机联通检查、备份与回滚方案；APK 变更还需重建、签名和覆盖安装验证。

4. **只改文档**
   - 不改运行版本，不重启 N1 服务；提交文档即可。

所有会改 N1 运行文件的操作都应：先备份、再覆盖、只重启网页服务、最后检查版本、页面、网关和 Tailscale。多个需求尽量合并部署，避免反复中断服务。

## 交接重点

- 下一次接手时先看 `README.md`、`CHANGELOG.md`、`VALIDATION.md` 和本文。
- 不要把 `work/`、APK/AAB、JKS/证书、`.env`、WAV、截图或诊断文件提交进仓库。
- 保持 0.2.17 录音懒加载和 0.2.18 自然变声链路，不要在录音页增加新的轮询或 WAV 预加载。
- 语音识别优先 SenseVoice，但不要删除 Vosk 回退；生产固定中文和 ITN。默认 3 线程，4 线程会占满 N1 四核，未经负载测试不要改默认值。
- 录音页后台准备只处理最近 2 条、30 秒以内录音，保持顺序执行；不要改成并发转写或自动下载 WAV，否则会重新引入 N1 和浏览器卡顿。
- 不要自动触发真实 RF 发射；真实音色、双守候接收效果、单守 A/B 实际接收效果和 iPhone PTT 延迟由用户手动确认。
- APRS/信令只做接收侧分析；不要把它扩展成自动回传、自动改频或自动发信令。真实空中信号验收前，不要宣称 9600 baud、DCS 或数字集群支持。
- GitHub 发布说明以新增功能为主，界面调整一句带过；每个版本在 `CHANGELOG.md` 中明确标注新增功能。
