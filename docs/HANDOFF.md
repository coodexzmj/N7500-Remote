# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.20-n1`（服务端/网页 `0.2.20-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.20-n1` 部署，网页服务运行中，服务版本回读为 `0.2.20-n1`。
- 本版把 iPhone PTT 预热、接收常开与静音、双守候 Live Radio、接收守候 B 信道独立切换、独立信道页签、登录页精简与设备信道删除修复合并为一次部署，没有拆成多个小版本上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装。
- 蓝牙网关复验 connected / ready；本轮只重启 N1 网页服务，网关自动恢复，未使用 force-stop，未重启 tailscaled，未重建或重装 APK。
- 局域网入口 `http://192.168.0.42:8081/` 与本机页 `/local-webview` 均返回 200；Tailscale 在线并保留 Serve。
- 自动回归：Python `49/49` 通过，Node 音频/页面检查通过，语法编译通过。
- 本轮未触发真实 RF 发射；iPhone 实机 PTT 延迟、双守候实际接收效果和自然变声音色仍需用户手动试听确认。

## 本版要点

### iPhone PTT 预热

- 进入网页并取得发射许可后自动申请麦克风、唤醒 AudioContext、加载 AudioWorklet。
- 正常松开 PTT 后保留准备状态；页面隐藏、控制连接断开或 `pagehide` 才释放。
- `ptt_start` 前先完成音频图与音频唤醒，减少第一次按下后的等待和时长跳动。

### 接收常开与静音

- 控制连接打开后自动 `startListening()`，接收默认常开。
- Live Radio 提供静音开关：非 iPhone 使用播放增益置零，iPhone 直播线路跳过静音增益。
- 静音后音频 WebSocket、场强和录音状态继续更新。
- 状态页按钮改为“恢复接收”。

### 双守候 Live Radio

- 双守候开关、接收静音、两条信道卡和 PTT 发射信道单选集中在 Live Radio。
- 每条信道卡包含信道名、RX/TX 频率、场强和信道选择。
- 发射守候对应 A/手动发射信道；接收守候对应 B 信道。
- 新增 `select_rx_channel`：切换 B 信道前备份设置块，写入后回读确认 `channel_b`、`dual_watch`、`channel_a` 与 `scan`。
- `patch_watch_channel` 只修改 B 信道与双守候位，不改动 A/发射信道。

### 信道与频率页签

- 信道与频率从 Live Radio 拆成独立页签，放在控制页签后。
- 保留信道名、频率、亚音、功率组合写入与设备信道删除。
- 0.2.19 的设备信道删除读回为空的逻辑继续生效。

### 登录页精简

- 登录页已去除安卓网关源码、发布说明和密钥说明，只保留必要连接与密钥输入。
- 相关说明保留在仓库文档中，不在登录页展示。

## 验证结果

本机自动回归：

```powershell
cd server
$env:PYTHONIOENCODING='utf-8'
python -m py_compile app.py protocol.py audio.py streaming.py tailscale_manager.py test_radio.py
python -m unittest -v test_radio.py
node test_worklet.cjs
```

结果：

- Python 3.12：`49/49` 通过。
- Node：自然音色、TX-only 边界、iPhone PTT 预热生命周期、双守候 Live Radio、静音、独立信道页签、录音懒加载和页面语法检查通过。
- Python 语法编译通过。
- 本地 Chrome：390 × 844 视口，登录页和四个页签可加载；双守候、静音、PTT 单选、独立信道页签和设备信道删除控件存在；无页面 JavaScript 错误；录音页 0 个 WAV 预下载。
- N1 冒烟：`/` 与 `/local-webview` 200；登录后 `/api/system` 版本 `0.2.20-n1`；网关 connected / ready；未触发真实 RF 发射。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 部署备份：`/data/n7500-server/backups/pre-0.2.20-n1-20261206-113858`
- 本轮覆盖 `app.py`、`protocol.py`、`static/index.html`，不涉及 APK 与 tailscaled。
- 部署只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`。

## 回滚方式

如需回到部署前状态，用备份目录中的同名三个文件覆盖服务目录：

```text
/data/n7500-server/backups/pre-0.2.20-n1-20261206-113858/app.py
/data/n7500-server/backups/pre-0.2.20-n1-20261206-113858/protocol.py
/data/n7500-server/backups/pre-0.2.20-n1-20261206-113858/static/index.html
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