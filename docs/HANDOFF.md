# 交接文档

更新日期：2026-12-06
当前版本：`v0.2.18-n1`（服务端/网页 `0.2.18-n1`，安卓 APK `0.2.4-n1` / versionCode 6）

## 当前状态

- N1 已完成 `0.2.18-n1` 部署，网页服务运行中。
- 本版把 `0.2.17-n1` 的录音按需加载与 `0.2.18-n1` 的自然变声合并为一次部署，没有分两次上线。
- 安卓 APK 未改动，不需要重建、签名或覆盖安装。
- 蓝牙网关保持 connected / ready；Tailscale 已连接，Serve 仍为 `https://n7500-n1.tail7f8d52.ts.net`。
- 远程页 `/`、本机页 `/local-webview`、自然变声脚本 `/natural-voice.js` 均返回 200。
- 远程页与本机页均提供 14 档变声：原声、4 档甜蜜女生、2 档萝莉音、2 档御姐音、4 档低沉男声、机器人。
- 实机录音页检查：521 条气泡默认创建 0 个音频元素、未下载任何 WAV，切换页签耗时约 250 ms。
- 真实无线电上的新音色尚未做人耳验收；应继续由用户本人手动 PTT 试听，自动检查不会触发发射。

## 本版要点

- 新增 `server/static/natural-voice.js`，远程页加载该 ES5 TD-PSOLA 引擎。
- `server/static/local-webview.html` 内嵌同一套引擎，兼容 N1 旧 WebView / Chromium 52。
- 变声只作用于麦克风到 TX 上行，不进入 RX 接收播放。
- 录音页保持气泡默认不下载 WAV，点击播放才加载对应录音文件。
- 未修改蓝牙 SPP、WSS 鉴权、PTT 所有权、RX 音频、录音生成和 Tailscale 联通逻辑。

## 验证结果

本机自动回归：

```powershell
cd server
python -m py_compile app.py audio.py protocol.py streaming.py tailscale_manager.py test_radio.py
python -m unittest -v test_radio.py
node test_worklet.cjs
```

结果：

- Python 3.12：`42/42` 通过。
- Node：自然音色、TX-only 边界、ES5 兼容、录音懒加载、页面语法检查通过。
- Python 语法编译通过。
- 本机 Chrome：远程页与本机页均可加载，均显示 14 档选项，且无页面脚本错误。
- N1 实机：版本、页面、网关、Tailscale、录音懒加载检查通过。

## N1 部署信息

- ADB：`C:\Users\Zhang minjun\Documents\Codex\2026-12-04\new-chat\work\platform-tools\adb.exe`
- 设备：`192.168.0.42:5555`
- 服务目录：`/data/n7500-server/rootfs/opt/n7500/app/server`
- 局域网入口：`http://192.168.0.42:8081`
- Tailscale Serve：`https://n7500-n1.tail7f8d52.ts.net`
- 部署备份：`/data/n7500-server/backups/pre-0.2.18-n1-20261206-093813`
- 只重启 N1 网页服务，不停止安卓 APK 蓝牙网关，也不重启 tailscaled。

## 回滚方式

如需回到部署前状态，可在 N1 上用备份目录中的 `app.py`、`index.html`、`local-webview.html`、`pcm-worklet.js` 覆盖服务目录，并删除新增的 `static/natural-voice.js`；然后只重启 N1 网页服务。不要卸载或重装 APK。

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
- 不要自动触发真实 RF 发射；真实音色由用户手动 PTT 试听。
