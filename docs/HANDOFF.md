# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.21-n1`（服务端/网页 `0.2.21-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.21-n1` 部署，网页服务运行中，`/api/system` 回读版本为 `0.2.21-n1`。
- 本版把录音语音转文字、原版 HT 语义双守候、手动日/夜切换、PTT 状态色和界面调整合并为一次部署，没有拆成多个小版本上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装；本轮只覆盖 N1 服务端与网页文件。
- 蓝牙网关复验 connected / ready；本轮只重启 N1 网页服务，未 force-stop APK，未重启 tailscaled，未触发真实 RF 发射。
- 远程页 `/` 与本机页 `/local-webview` 均返回 200；Tailscale 在线并保留 Serve。
- 自动回归：Python `51/51` 通过，Node 音频/页面检查通过，语法编译通过。
- 语音识别引擎已在 N1 完成一次既有录音实测；本地已知样本“这是一个语音转文字测试”识别一致。

## 本版要点

### 录音语音转文字

- 录音页每个气泡提供“转文字”按钮，点击后才发起识别。
- N1 使用离线 Vosk 中文小模型，不把录音或识别请求发送到外部服务。
- 识别结果保存到服务端缓存，重复点击直接读取缓存。
- 录音页保持懒加载：进入页签不下载 WAV，也不预加载模型；只有点击播放才下载音频，只有点击转文字才加载模型。

### 原版 HT 双守候

- 双守由电台固件完成，网页不做 A/B 扫描模拟。
- `doubleChannel` 语义：`0=关闭双守`，`1=双守且选中 A`，`2=双守且选中 B`；判断双守开启使用 `doubleChannel != 0`。
- `scan` 独立于双守；开启双守、切换 selected VFO 或修改 A/B 槽位都会确认清扫描。
- `currChId` 是当前接收信道，不等于主发射信道；B 正在接收不代表 PTT 已切到 B。
- PTT 走固件当前 selected VFO；`select_tx_vfo` 只改 `doubleChannel`，不改 A/B 槽位。
- A/B 是独立信道槽位；`set_watch_channel` 只改对应槽位，不改 selected VFO。
- 开启双守时保留原 `1/2` 选择，原为 `0` 或异常则设为 `1`；关闭双守设为 `0`。
- 双守开启时 A 槽位信道不可删，B 槽位正在使用的信道也不可删。

### 界面与操作

- Live Radio 显示 A/B 双信道卡，每张卡包含信道名、RX/TX 频率、场强和信道选择。
- PTT 单选集中在 Live Radio；A/B 槽位切换与 PTT VFO 选择是两个独立动作。
- 远程页提供手动日/夜切换并本地保存；PTT 待机红色、发射中绿色。
- 页面顶部标题行已移除；具体视觉调整不在交接里展开。

## 验证结果

本机自动回归：

```powershell
cd server
$env:PYTHONIOENCODING='utf-8'
python -m py_compile app.py protocol.py audio.py streaming.py tailscale_manager.py transcribe.py test_radio.py
python -m unittest -v test_radio.py
node test_worklet.cjs
```

结果：

- Python 3.12：`51/51` 通过。
- Node：自然音色、TX-only 边界、iPhone PTT 预热生命周期、原版 HT 双守候界面、日/夜切换、PTT 状态色、语音转文字控件、录音懒加载和页面语法检查通过。
- Python 语法编译通过。
- 本地已知语音样本“这是一个语音转文字测试”识别输出一致；首次约 1.8 秒，缓存约 0.2 秒。
- N1 冒烟：`/` 与 `/local-webview` 200；`/api/system` 版本 `0.2.21-n1`；网关 connected / ready；语音识别引擎完成一次既有录音实测；未触发真实 RF 发射。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 部署备份：`/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230`
- 本轮覆盖：`app.py`、`protocol.py`、`transcribe.py`、`requirements.txt`、`static/index.html`、`static/local-webview.html`。
- Vosk 模型：`/data/n7500-server/rootfs/opt/n7500/data/vosk/vosk-model-small-cn-0.22`。
- N1 rootfs 为 Ubuntu 22.04 arm64；本轮在 chroot 内安装 `libatomic1`，解决 Vosk 动态库加载失败。
- 部署只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`。

## 回滚方式

如需回到部署前运行状态，从备份目录复制同名文件覆盖服务目录；备份中没有 `transcribe.py`，因此不要新增该文件。Vosk 模型和 `libatomic1` 可保留，不影响旧版运行。

```text
/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230/app.py
/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230/protocol.py
/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230/requirements.txt
/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230/static/index.html
/data/n7500-server/backups/pre-0.2.21-n1-20261206-1230/static/local-webview.html
```

覆盖后只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`。不要卸载或重装 APK，不要重启 tailscaled。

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
- 不要自动触发真实 RF 发射；真实音色、双守候接收效果和 iPhone PTT 延迟由用户手动确认。
- GitHub 发布说明以新增功能为主，界面调整一句带过；每个版本在 `CHANGELOG.md` 中明确标注新增功能。