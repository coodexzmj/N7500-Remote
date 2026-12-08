# N7500 Remote 0.3.0-n1 安装说明

本版本的全部软件都装在**一台安卓设备**上（插着电台的那台）：

```
安卓设备（同一台机器）
├─ 网关应用（APK）      蓝牙 ⇄ VR-N7500
└─ 服务端服务（Python） 网页 + 音频转发 + 录音，监听 127.0.0.1:8081
        ▲
        └── 手机 / 电脑 / 平板：只开浏览器访问
```

其他设备（你的手机、电脑）**不需要安装任何东西**，用浏览器打开这台安卓设备的地址即可。

## 0. 安装包清单

| 文件 | 说明 |
| --- | --- |
| `n7500-remote-gateway-0.3.0-n1.apk` | 网关应用，versionCode 8 / versionName 0.3.0-n1 |
| `n7500-server-0.3.0-n1.tar.gz` | 服务端源码包（含 server/、deploy/、docs/、README 等） |
| `SHA256SUMS.txt` | 两个包的 SHA-256 校验值 |

```bash
sha256sum -c SHA256SUMS.txt
```

## 1. 准备条件

- **安卓设备**：Android 8.0（API 25）及以上，能装 APK、具备 root（服务端跑在 proot 环境，`su` 可用）
- **电台**：威诺 VR-N7500（HT），已与这台安卓设备蓝牙配对过
- **可选**：Tailscale 账号（异地访问）、USB 数据线（从电脑部署/调试）

## 2. 在这台安卓设备上安装网关应用

1. 把 `n7500-remote-gateway-0.3.0-n1.apk` 传到设备安装，允许"安装未知来源应用"
   - 本包使用 **Android 调试签名**（内部使用）；升级时若提示签名冲突，先卸载旧版（会清掉应用内保存的令牌）
2. 打开网关应用：
   - 授予蓝牙权限 → 选择 VR-N7500 → 连接
   - 授予通知权限（前台服务保活需要）
   - 关闭"电池优化 / 后台限制"，加入自启动白名单（避免网关被杀）
3. 网关默认连接 `ws://127.0.0.1:8081/gateway`（本机服务端），无需填外网地址
   - 应用内"设置"可复制配对令牌，与 `.env` 的 `GATEWAY_TOKEN` 保持一致

## 3. 在同一台设备上部署服务端

### 3.1 解包

```bash
su
mkdir -p /data/n7500-server && cd /data/n7500-server
tar -xzf n7500-server-0.3.0-n1.tar.gz
```

> 现有布局：`rootfs/`（proot 根文件系统，内含 `/opt/n7500`）、`start.sh`、`stop.sh`、`backups/`。

### 3.2 Python 环境（proot/chroot 内）

```bash
chroot /data/n7500-server/rootfs /bin/bash
python3 -m venv /opt/n7500/venv
/opt/n7500/venv/bin/pip install -r /opt/n7500/app/server/requirements.txt
exit
```

### 3.3 配置 `.env`

`/opt/n7500/.env`（在 rootfs 内）关键项：

| 键 | 作用 | 示例 |
| --- | --- | --- |
| `CONTROL_TOKEN` | 网页登录口令 | 随机长串 |
| `GATEWAY_TOKEN` | 与网关应用配对的令牌 | 与网关设置里显示一致 |
| `DATA_DIR` | 录音与备份目录 | `/opt/n7500/data` |
| `TRANSCRIBE_ENABLED` | 是否启用语音转写 | `false` |

### 3.4 启动

```bash
su
/data/n7500-server/start.sh          # 启动服务端（含 tailscaled）
/data/n7500-server/stop.sh           # 停止
```

服务端监听 `0.0.0.0:8081`；网关应用走 `127.0.0.1:8081`，浏览器走设备 IP 或 Tailscale 域名。

### 3.5 开机自启

- 网关应用：在应用设置里开启"开机自启 + 前台服务"
- 服务端：用 Magisk `service.d` 或守护脚本调起 `start.sh`（`deploy/n7500.service` 是 systemd 版，Android 上改用脚本）

> 从电脑升级用 `deploy/n1-update.ps1`：预检版本 → 备份 → 推送 → SHA-256 校验 → 重启 → 版本核对。

## 4. 首次联通检查

1. 网关应用显示"已连接电台"；服务端 `/healthz` 返回 200
2. 浏览器打开 `http://<安卓设备IP>:8081/`，输入 `CONTROL_TOKEN` 登录 → 顶部应显示 **电台在线 / 接收就绪**
3. 若显示"网关离线"：确认网关应用在前台服务中、`GATEWAY_TOKEN` 一致
4. **按住 PTT 说话**：网页需授权麦克风；发射授权由网关应用侧控制
5. 收不到声音：看状态页音频诊断（采样率 / 缓冲 / 掉帧），再看控制页"接收音量"是否被调到 0

## 5. 异地访问（可选）

- 在这台安卓设备上安装 Tailscale 并登录：状态页 → "Tailscale" 卡片 → "生成登录链接"，在浏览器完成授权
- 之后用 `https://<设备名>.<tailnet>.ts.net/` 访问，证书自动签发
- 也可用 `deploy/Caddyfile` 反代到自有域名

## 6. 升级与回退

### 服务端

```powershell
# 电脑侧（adb 连接安卓设备）
./deploy/n1-update.ps1
```

流程：预检版本 → 备份到 `/data/n7500-server/backups/pre-<版本>-<时间>` → 推送 → SHA-256 校验 → 重启 → 版本核对。
回退：按脚本结尾输出的命令把备份目录拷回即可。

### 网关应用

直接安装同签名的新版本覆盖安装。若改了签名，需先卸载（会清掉令牌，需重新配对）。

## 7. 常见问题

| 现象 | 处理 |
| --- | --- |
| 网页卡在登录页 | 检查 `CONTROL_TOKEN`；用无痕窗口排除旧 Cookie |
| 连接后立刻"网关离线" | 网关应用被后台清理；加自启动白名单，关闭电池优化 |
| 网关提示连不上 127.0.0.1:8081 | 服务端没起来：`/data/n7500-server/start.sh`，再看服务端日志 |
| 有画面无声音 | 状态页音频诊断看 `format/packets`；iPhone 需先轻触页面再按住 PTT |
| PTT 点了没反应 | 确认"发射已授权"；若刚用过数据模式（电码/SSTV），等上一次发射结束 |
| 网页部分按钮无效 | 强制刷新（可能是旧缓存脚本），或从后台划掉页面重进 |
| APRS 识别为空 | 守候信道不在 144.640（APRS 页有提示，可一键开启 APRS 守候） |

## 8. 版本对照

| 组件 | 版本 |
| --- | --- |
| 服务端 / 网页 | `0.3.0-n1` |
| 网关应用 | `0.3.0-n1`（versionCode 8） |
| 协议库 benlink | 随仓库 vendored |

---
安装完成后建议先读 `docs/FEATURES.md` 了解各页签能力，再按 `VALIDATION.md` 的现场检查项逐条确认。
