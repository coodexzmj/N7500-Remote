# 交接文档

更新日期：2026-12-07
当前版本：`v0.2.28-n1`（服务端/网页 `0.2.28-n1`，安卓 APK `0.2.5-n1` / versionCode 7）

## 当前状态

- N1 已部署 `0.2.28-n1`，局域网与 Tailscale 远程页均返回 200；`/api/system` 回读版本为 `0.2.28-n1`。
- 蓝牙网关 connected / ready，Tailscale online 且 Serve 开启；`radio.recording=true`、`tx_enabled=true`、`ptt_active=false`。
- 本版把 TTS、摩尔斯、APK 操控台与菜单、发射许可、录音三点菜单、APRS 独立频率/开关、iPhone PTT 预热、双守候显示修复和 13 档自然变声合并为一次测试与一次 N1 部署。
- 自动回归：Python `56/56`、Node 页面/音频检查、Python 语法编译通过；N1 摩尔斯与 TTS 接口实机冒烟通过。
- 安卓 APK `0.2.5-n1` / versionCode 7 已构建、签名并覆盖安装；仓库不提交 APK、证书或签名密码。
- 本轮未触发真实 RF 发射，未删除真实有频信道，未重启 tailscaled。

## 0.2.28-n1 新增功能

### 发射工具

- 控制页新增文字转语音，提供 4 套中文模板与浏览器本机试听。
- 控制页新增字母/数字转摩尔斯，服务端 `/api/morse` 返回标准电码，浏览器可用 700 Hz 试听。
- 这两项当前都只是本机试听工具，不自动触发 PTT，也尚未把生成音频送入 TX 调制链路。
- 录音气泡右侧三点菜单新增“语音转文字 / 摩尔斯解码 / 下载 WAV”；不再自动批量转写，也不自动下载 WAV。

### 安卓 APK

- 主页面新增“打开操控台”按钮，可直接进入 N1 本机控制台。
- APK 菜单按苹果风格分组，集中显示连接、控制台、发射许可、控制密钥和 Tailscale。
- N1 现有部署中的发射许可已开启，可在 APK 中关闭或重新开启并持久化；源码新建实例缺省仍为关闭。网页不会自动发射，真实发射仍只由本人按下 PTT。
- APK 先加载操控台再请求麦克风；即使麦克风被拒绝，仍可收听和查看状态。

### 接收与界面

- APRS 页新增独立监听频率与开关；仍只分析接收音频，不自动发信标、不回传。
- iPhone 进入网页并取得发射许可后，提前完成麦克风、音频会话与工作线程预热。
- 双守候 A/B 场强按固件接收侧状态显示；关闭双守后可点击 A/B 卡片切换单守线路。
- 信道下拉保留操作者临时选择，不再被状态刷新拉回当前频道；信道页在手机上一屏显示。
- 13 档自然变声为原声、4 档甜蜜女生、2 档萝莉音、2 档御姐音、4 档低沉男声；机器人电子音已移除。
- 1 秒以下录音不显示；录音来源继续标注 A/B 线路和信道名称。

## 验证边界

- 文字转语音与摩尔斯：本机试听通过，未接入 TX 调制链路。
- 自然变声：音频图、预设接线、TX-only 边界和生命周期自动测试通过；真实 N7500 RF 音色仍需人工试听。
- 双守候：接收侧判定逻辑和页面自动检查通过；真实 A/B 空中来信号路仍需现场确认。
- APRS / DTMF / CTCSS：合成信号与只读边界通过；真实弱信号、误报率和多路径仍需现场确认。
- iPhone PTT：预热代码和浏览器检查通过；真实网络与手机手感仍需人工复验。
- 信道删除：自动测试和非破坏性冒烟通过；没有删除真实有频信道，真实设备删除应在明确确认后单独操作。
- APRS 当前不支持 9600 baud、DCS 或数字集群信令。
- N1 Python 3.10 的“大块聚合突发”历史专项仍需在后续完整硬件回归中重跑。

## 更换网络环境

- N1 的局域网地址通常由路由器 DHCP 分配；换路由器、换网段或恢复出厂后，`192.168.x.x` 地址可能变化。
- Tailscale 设备名和 `*.ts.net` 域名通常不变；换网后先检查 Tailscale Online 与 Serve 是否开启。
- 再检查 N1 网页服务、安卓网关 `ws://127.0.0.1:8081/gateway` 和电台蓝牙连接。
- 普通换 Wi-Fi、换运营商或换路由器一般不需要改电台信道频率；只有频道规划改变时才改频率。

## 小版本变更流程

不必为了一个字体或一条文案机械走完整大版本流程，但生产底线不能省。

1. **仅文案 / 字体 / 样式**
   - 多个同类需求合并成一个小版本。
   - 做页面加载和目标页面复验，发布前跑一次自动回归。
   - 不重建 APK；只备份并部署网页，再做 `/api/system` 与页面冒烟。

2. **网页功能 / 音频图 / 录音页行为**
   - 多个需求一次性修改、测试、提交和部署。
   - 必须跑 Python 全量回归、Node 页面/音频检查与真实浏览器检查。
   - 涉及录音、音频或移动端时，在 N1 复验对应页面和网络加载。

3. **服务端协议 / 鉴权 / 蓝牙 SPP / PTT / APK**
   - 使用完整回归、N1 实机联通检查、备份与回滚方案。
   - APK 变更还需构建、签名和覆盖安装验证。

4. **只改文档**
   - 不改运行版本，不重启 N1 服务，提交文档即可。

多个需求应尽量合并测试、一次部署，避免反复中断服务；但涉及真实 RF 发射、真实信道写入或关键安全边界时，必须单独确认。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 本版部署前备份：`/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150`
- 本轮覆盖：`app.py`、`audio.py`、`morse.py`、`signal_monitor.py`、`requirements.txt`、`static/index.html`、`static/local-webview.html`。
- 部署只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`，未重启 tailscaled，未 force-stop APK。
- N1 已安装并验证 `edge-tts==7.2.3`；SenseVoice/Vosk 模型路径保持不变。
- 服务端文件 SHA-256：
  - `app.py`：`167A7360AFE060800EDB156C53D0923040D1EED286CDD62F31140A2CAB8AF334`
  - `morse.py`：`9AA9D58D98658EABE31A093855C7BCEF3898D8D7253C9F2B9B336435ACCE96F3`
  - `static/index.html`：`068ED2BEFEE685AF76B0667AC82C6B0546AB48BE57949B01612F28F4ECDCCE6E`
  - `static/local-webview.html`：`D55CFB6283518301AEA5B5C93B8F53A2BF149F6029E8CA5DC63E89294F4BC7CC`

## 回滚方式

如需从 `0.2.28-n1` 回到上一运行时版本：

```text
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/app.py
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/audio.py
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/morse.py
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/signal_monitor.py
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/requirements.txt
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/static/index.html
/data/n7500-server/backups/pre-0.2.28-n1-final-20261207-015150/static/local-webview.html
```

复制回服务目录后，只执行 N1 停止/启动脚本，再检查 `/api/system`、页面、网关与 Tailscale。不要重置 `.env`，不要卸载 APK，不要重启 tailscaled。

## 交接重点

- 下一次接手先看 `README.md`、`CHANGELOG.md`、`VALIDATION.md` 和本文。
- 不提交 `work/`、APK/AAB、JKS/证书、`.env`、WAV、截图、诊断文件或临时脚本。
- 保持录音懒加载和三点菜单；不要重新增加进入录音页自动批量转写或 WAV 预加载。
- 语音识别优先 SenseVoice，保留 Vosk 回退；默认中文、ITN、3 线程。
- 不要自动触发真实 RF 发射；真实变声音色、双守候接收、APRS 弱信号和 iPhone PTT 由使用者手动确认。
- APRS/信令只做接收侧分析，不扩展为自动回传、自动改频或自动发信令。
- 设备信道删除会改写电台存储槽位，操作前必须备份并明确确认。
