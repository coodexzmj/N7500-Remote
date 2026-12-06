# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.25-n1`（服务端/网页 `0.2.25-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.25-n1` 部署，网页服务运行中；局域网与 Tailscale 远程页 `/` 均返回 200，`/api/system` 回读版本为 `0.2.25-n1`。
- 本版把“单守 A/B 卡片切换”“录音来源标注”“信道与频率下拉修复”和手机界面调整合并为一次测试与部署，没有拆成多个小版本上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装；本轮只覆盖 N1 服务端与远程网页文件，不覆盖 `static/local-webview.html`。
- 蓝牙网关复验 connected / ready；Tailscale 在线并保留 Serve。本轮只重启 N1 网页服务，未 force-stop APK，未重启 tailscaled，未触发真实 RF 发射。
- 自动回归：Python `53/53` 通过，Node 音频/页面检查通过，语法编译通过；本地浏览器已复验信道下拉可选择且编辑区立即刷新。

## 本版要点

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
- 部署备份：`/data/n7500-server/backups/pre-0.2.25-n1-20261206-141947`
- 本轮覆盖：`app.py`、`audio.py`、`static/index.html`。
- 不覆盖：`static/local-webview.html`。本机 WebView 页保持旧版功能，未同步新增单守 A/B 卡片切换和录音来源显示。
- Vosk 模型：`/data/n7500-server/rootfs/opt/n7500/data/vosk/vosk-model-small-cn-0.22`。
- 部署只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`。

## 回滚方式

如需回到部署前运行状态，从备份目录复制同名文件覆盖服务目录；不要覆盖 `protocol.py`、`transcribe.py`、`requirements.txt` 或 `static/local-webview.html`。

```text
/data/n7500-server/backups/pre-0.2.25-n1-20261206-141947/app.py
/data/n7500-server/backups/pre-0.2.25-n1-20261206-141947/audio.py
/data/n7500-server/backups/pre-0.2.25-n1-20261206-141947/static/index.html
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
- 不要自动触发真实 RF 发射；真实音色、双守候接收效果、单守 A/B 实际接收效果和 iPhone PTT 延迟由用户手动确认。
- GitHub 发布说明以新增功能为主，界面调整一句带过；每个版本在 `CHANGELOG.md` 中明确标注新增功能。
