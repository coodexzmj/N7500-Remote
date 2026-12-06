# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.19-n1`（服务端/网页 `0.2.19-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.19-n1` 部署，网页服务运行中。
- 本版把双守候、手动发射信道、信道名、空信道 UI 与既有录音懒加载/自然变声链路合并为一次部署，没有拆成多个小版本上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装。
- 蓝牙网关最终复验 connected / ready；Tailscale 在线，Serve 仍为 `https://n7500-n1.tail7f8d52.ts.net`。网页服务重启后网关线程未自动恢复，已用 APK 自带停止/启动按钮只重启网关服务，未使用 force-stop，未重建或重装 APK。
- 局域网入口 `http://192.168.0.42:8081` 与 Tailscale Serve 入口均返回 200。
- 远程页 `/`、本机页 `/local-webview`、自然变声脚本 `/natural-voice.js` 均可访问。
- 实机验证：双守候开启/关闭、手动发射信道、信道名写入与恢复、删除后空信道显示均通过；接收侧漂移时发射信道不漂移由自动回归覆盖。
- 实机录音页复验：570 条气泡默认创建 0 个音频元素、0 个 WAV 请求，浏览器无控制台错误。
- 本轮未触发真实 RF 发射；自然变声的真实无线电音色和双守候实际接收守候效果仍需用户手动试听/确认。

## 本版要点

- 双守候开启前备份设置块，写入后读回确认；关闭时同样读回确认。
- 双守候开启后，发射信道由 `tx_channel` 固定；接收侧漂移、信道写入或 PTT 准备阶段不会让发射信道自动漂移。
- 双守候开启时，网页切换按钮发送 `select_tx_channel`；关闭时恢复原 `select` 行为。
- 信道名固定写入信道块偏移 `15:25`，使用 GB18030，最多 10 字节；超长拒绝，留空清除，写入后读回验证。远程页与本机页输入检查都按 GB18030 估算，本机页不使用 TextEncoder。
- 删除设备信道后，读回频率/名称均为空的槽位标记 `empty=true`，页面显示“空信道（可写入）”。
- 远程页与 N1 本机页均已适配；本机页保持 ES5 / Chromium 52 兼容。
- 未修改蓝牙 SPP、WSS 鉴权、PTT 所有权、RX 播放、录音生成和 Tailscale 联通逻辑。

## 验证结果

本机自动回归：

```powershell
cd server
python -m py_compile app.py audio.py protocol.py streaming.py tailscale_manager.py test_radio.py
python -m unittest -v test_radio.py
node test_worklet.cjs
```

结果：

- Python 3.12：`47/47` 通过。
- Node：自然音色、TX-only 边界、双守候/信道名 UI、ES5 兼容、录音懒加载、页面语法检查通过。
- Python 语法编译通过。
- Headless Chrome：远程页与本机页可加载，双守候/信道名控件存在，无控制台错误；录音页 570 条气泡、0 音频元素、0 WAV 请求。
- N1 实机：版本、页面、网关、Tailscale、双守候、手动发射信道、信道名、空信道和录音懒加载检查通过。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 初始部署备份：`/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526`
- 最终静态修正备份：`/data/n7500-server/backups/pre-0.2.19-n1-staticfix-20261206-104723`
- 初始部署覆盖 `app.py`、`protocol.py`、`static/index.html`、`static/local-webview.html`；最终静态修正仅覆盖两个静态页面文件。
- 部署中只重启 N1 网页服务，不重启 tailscaled；网关恢复仅使用 APK 界面自带停止/启动，不使用 force-stop，不重建或重装 APK。

## 回滚方式

如需回到部署前状态，可用备份目录中的同名四个文件覆盖服务目录：

```text
/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526/app.py
/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526/protocol.py
/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526/static/index.html
/data/n7500-server/backups/pre-0.2.19-n1-20261206-103526/static/local-webview.html
```

覆盖后只执行 `/data/n7500-server/stop.sh` 和 `/data/n7500-server/start.sh`，不要卸载或重装 APK。如只需要回退最终静态修正，可用 `pre-0.2.19-n1-staticfix-20261206-104723` 中的两个静态页面文件覆盖后再重启网页服务。

## 后续变更流程

小版本不需要机械重复完整大版本流程，但生产底线仍需保留。建议按影响面分级：

1. **仅文案 / 字体 / 样式调整**
   - 多个同类需求合并到同一个小版本。
   - 本地完成改动后做页面加载和界面检查；发布前仍跑一次自动回归（总耗时约 10 秒）。
   - 不重建 APK；只部署网页文件，部署前备份、部署后做页面与 `/api/system` 冒烟检查。

2. **网页功能 / 音频图 / 录音页行为调整**
   - 合并多个需求为一个小版本，一次性修改、测试、提交和部署。
   - 必须跑 Python 全量回归、Node 页面/音频图检查和真实浏览器页面检查。
   - 涉及录音或音频时，需在 N1 实机复验对应页面和网络加载行为。

3. **服务端协议、鉴权、蓝牙 SPP、PTT 所有权或 APK 调整**
   - 不与其它需求混在同一个版本。
   - 使用完整测试、实机联通检查、备份与回滚方案；APK 变更还需重建、签名和覆盖安装验证。

4. **只改文档**
   - 不改运行版本，不重启 N1 服务；提交文档即可。

所有会改 N1 运行文件的操作都应：先备份、再覆盖、只重启网页服务、最后检查版本、页面、网关和 Tailscale。多个需求尽量合并部署，避免反复中断服务。

## 交接重点

- 下一次接手时先看 `README.md`、`CHANGELOG.md`、`VALIDATION.md` 和本文。
- 不要把 `work/`、APK/AAB、JKS/证书、`.env`、WAV、截图或诊断文件提交进仓库。
- 未经用户明确要求，不要推送 GitHub。
- 不要自动触发真实 RF 发射；真实音色和双守候接收效果由用户手动确认。
- 保持 0.2.17 录音懒加载和 0.2.18 自然变声链路，不要在录音页增加新的轮询或 WAV 预加载。
