# N1 远程更新（不在同一网络）

N1 与操作电脑通常不在同一个局域网。只要两端都登录同一个 tailnet，就用 `deploy/n1-update.ps1`
经 Tailscale 更新 N1，不需要任何局域网或 USB。

## 前提

| 项 | 要求 | 检查方式 |
| --- | --- | --- |
| 电脑侧 Tailscale | 已登录且在线 | `tailscale status` |
| N1 侧 Tailscale | `tailscaled` running，设备在线 | `tailscale status` 里 `n7500-n1` 显示 `active` |
| N1 主机名 | MagicDNS 名 `n7500-n1` 可解析 | `tailscale ping n7500-n1` |
| N1 adb over TCP | 5555 在监听 | `adb connect n7500-n1:5555` 后 `adb devices` 显示 `device` |
| N1 root | `su` 可用 | `adb -s n7500-n1:5555 shell su -c id` |

adbd 的网络端口由 `service.adb.tcp.port=5555` 控制；本机已执行
`setprop persist.adb.tcp.port 5555`，重启后 adbd 仍监听 5555。若某次重启后发现
`adb connect` 超时，先确认 N1 的 Tailscale 是否起来（`/data/n7500-server/start-tailscale.sh`），
再确认 `getprop persist.adb.tcp.port`；两者都正常但仍不通，才需要到设备旁用 USB 执行
`adb tcpip 5555`。

## 用法

```powershell
# 干跑：只打印版本、文件数与备份路径
powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1 -DryRun

# 正式更新（默认 13 个文件，自动备份、重启网页服务、回读版本）
powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1

# 只更新网页
powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1 -Files static/index.html

# 只覆盖文件、不重启（下次重启才生效）
powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1 -NoRestart

# 设备名不是 n7500-n1 或换了端口
powershell -ExecutionPolicy Bypass -File deploy/n1-update.ps1 -Serial n7500-n1:5555
```

脚本做的事：连接自检 → 备份到 `/data/n7500-server/backups/pre-<版本>-<时间>/` → 推送到
`/data/local/tmp/n7500-update` → 覆盖并 `chmod 644` → 逐文件比对 SHA-256 → 只跑
`stop.sh` + `start.sh` → 登录 `/api/system` 回读版本，与 `server/app.py` 的
`SERVER_VERSION` 不一致就报错并打印回滚命令。它不改 `.env`、不装/卸 APK、不重启 tailscaled、
不触发发射。

重启后安卓网关需要约 5–15 秒重新连上 `ws://127.0.0.1:8081/gateway`，脚本会最多轮询 6 次
（每次间隔 4 秒）等待 `connected/ready`，仍未连上只给警告，不影响版本校验。

## 失败排查

| 现象 | 处理 |
| --- | --- |
| `N1 is not reachable as n7500-n1:5555` | `tailscale status` 看 N1 是否 online；N1 重启后先跑 `/data/n7500-server/start-tailscale.sh` |
| `listed but offline` | `adb disconnect n7500-n1:5555` 再 `adb connect`；仍不行时确认 `service.adb.tcp.port` |
| 主机名解析不了 | 用 tailnet IP 兜底：`-Serial 100.x.y.z:5555`（IP 变化时重新在 `tailscale status` 里取） |
| 版本回读不一致 | 按脚本输出的 `cp -a <备份>/. <服务目录>/` 回滚，再跑 `stop.sh`/`start.sh` |
| 网关未连上 | 手机上 `org.radio.n7500gateway` 服务是否在跑；`am startservice -n org.radio.n7500gateway/.GatewayService` |

## 不依赖 adb 的兜底通道

1. **Tailscale SSH**（当前未启用）：在 N1 上执行 `tailscale up --ssh`（会短暂影响 Serve，需在场
   确认）后可 `ssh root@n7500-n1` 直接改文件。启用前请评估，不要把 SSH 暴露给非 tailnet 设备。
2. **物理通道**：N1 旁用 USB 线接电脑，`adb tcpip 5555` 重新打开网络调试后再恢复远程更新。
3. **局域网兜底**：同网段时可直接 `adb connect 192.168.x.x:5555`（历史上该地址换网后会失效，
   不要写进脚本默认值）。
