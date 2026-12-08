# N7500 Remote 0.3.0-n1 安装说明

本版本由两部分组成：**安卓网关 APK**（装在插着电台的手机上）与 **N1 服务端**（运行网页控制台的中枢）。
两者通过蓝牙（APK ↔ VR-N7500）和 WebSocket（APK ↔ N1 服务端）串起来；手机浏览器访问 N1 上的网页即可操作电台。

## 0. 安装包清单

| 文件 | 说明 |
| --- | --- |
| `n7500-remote-gateway-0.3.0-n1.apk` | 安卓网关，versionCode 8 / versionName 0.3.0-n1 |
| `n7500-server-0.3.0-n1.tar.gz` | N1 服务端源码包（含 server/、deploy/、docs/、README 等） |
| `SHA256SUMS.txt` | 两个包的 SHA-256 校验值 |

```bash
sha256sum -c SHA256SUMS.txt
```

## 1. 准备条件

- **电台**：威诺 VR-N7500（HT），已与手机蓝牙配对过
- **手机**：Android 8.0（API 25）及以上；需授予蓝牙、位置（Android 12 以下扫描用）、通知权限
- **N1 盒子**（或任意 Linux/Android 主机）：能装 Python 3.11+，与手机处于**同一网络**，用于跑网页控制台
- **可选**：Tailscale 账号（异地访问）、USB 数据线（N1 部署/调试）

## 2. 安装安卓网关 APK

1. 把 `n7500-remote-gateway-0.3.0-n1.apk` 传到手机（数据线 / 微信文件传输助手 / N1 的 `/` 下载都行）
2. 手机点开安装，允许"安装未知来源应用"
   - 本包使用 **Android 调试签名**（内部使用），升级安装时若提示签名冲突，请先卸载旧版（会丢失网关内保存的令牌）
3. 打开 **N7500 网关**：
   - 授予蓝牙权限 → 选择你的 VR-N7500 → 连接
   - 授予通知权限（前台服务保活需要）
   - 关闭系统的"电池优化 / 后台限制"，避免网关被杀（小米/华为需另设自启动白名单）
4. 网关页会显示 **服务器地址与配对令牌**，下一步要用到
   - 令牌也可在网关的"设置"里复制

> 电源与发热提醒：网关需要常驻前台服务，建议插着充电器使用；长时间守听时手机发热属正常。

## 3. 安装 N1 服务端

### 3.1 解包

```bash
# 在 N1 上（路径按实际调整）
mkdir -p /opt/n7500 && cd /opt/n7500
tar -xzf n7500-server-0.3.0-n1.tar.gz
ls server        # app.py protocol.py audio.py ... static/
```

### 3.2 Python 环境

```bash
python3 -m venv /opt/n7500/venv
/opt/n7500/venv/bin/pip install -U pip
/opt/n7500/venv/bin/pip install -r /opt/n7500/server/requirements.txt
```

### 3.3 配置 `.env`

```bash
cd /opt/n7500
python3 server/../deploy/create_env.py      # 或手动创建 .env
```

`.env` 关键项：

| 键 | 作用 | 示例 |
| --- | --- | --- |
| `CONTROL_TOKEN` | 网页登录口令 | 随机长串 |
| `GATEWAY_TOKEN` | APK 与服务端的配对令牌 | 与网关页显示一致 |
| `DATA_DIR` | 录音与备份目录 | `/opt/n7500/data` |
| `TRANSCRIBE_ENABLED` | 是否启用语音转写 | `false` |

### 3.4 启动

```bash
cd /opt/n7500/server
/opt/n7500/venv/bin/python app.py            # 默认监听 0.0.0.0:8081
```

浏览器打开 `http://<N1地址>:8081/` → 输入 `CONTROL_TOKEN` 登录。

### 3.5 开机自启（systemd）

```bash
sudo cp deploy/n7500.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now n7500
journalctl -u n7500 -f      # 看日志
```

> Android 上的 N1（本项目当前形态）用 `deploy/n1-update.ps1` 从 PC 部署，脚本会做推送、SHA-256 校验、重启与版本核对。

## 4. 首次联通检查

1. 打开网页 → 顶部应显示 **电台在线 / 接收就绪**
2. 若显示"网关离线"：检查 APK 是否保持前台、令牌是否与 `.env` 一致、手机与 N1 是否同网
3. **按住 PTT 说话**：需要网页授权麦克风；发射授权由网关侧（`TX_ENABLED`）控制
4. 收不到声音：先看状态页的音频诊断（采样率 / 缓冲 / 掉帧），再看控制页"接收音量"是否被调到 0

## 5. 异地访问（可选）

- 在 N1 上安装 Tailscale 并登录：状态页 → "Tailscale" 卡片 → 点"生成登录链接"，在手机浏览器完成授权
- 之后用 `https://<设备名>.<tailnet>.ts.net/` 访问，证书由 Tailscale 自动签发
- 也可用 `deploy/Caddyfile` 反代到自有域名

## 6. 升级与回退

### 网页/服务端

```powershell
# PC 侧（adb 连接 N1）
./deploy/n1-update.ps1
```

脚本流程：预检版本 → 备份到 `/data/n7500-server/backups/pre-<版本>-<时间>` → 推送 → SHA-256 校验 → 重启 → 版本核对。
回退：按脚本结尾输出的命令把备份目录拷回即可。

### APK

直接安装同签名的新版本覆盖安装。若改了签名，需先卸载（会清掉网关令牌，需重新配对）。

## 7. 常见问题

| 现象 | 处理 |
| --- | --- |
| 网页卡在登录页 | 检查 `CONTROL_TOKEN`；用无痕窗口排除旧 Cookie |
| 连接后立刻"网关离线" | APK 被后台清理；加自启动白名单，关闭电池优化 |
| 有画面无声音 | 状态页音频诊断看 `format/packets`；iPhone 需先轻触页面再按住 PTT |
| PTT 点了没反应 | 确认"发射已授权"；若刚用过数据模式（电码/SSTV），等上一次发射结束 |
| 网页部分按钮无效 | 强制刷新（可能是旧缓存脚本），或从后台划掉页面重进 |
| APRS 识别为空 | 守候信道不在 144.640（APRS 页有提示，可一键开启 APRS 守候） |

## 8. 版本对照

| 组件 | 版本 |
| --- | --- |
| 服务端 / 网页 | `0.3.0-n1` |
| 安卓网关 APK | `0.3.0-n1`（versionCode 8） |
| 协议库 benlink | 随仓库 vendored |

---
安装完成后建议先读 `docs/FEATURES.md` 了解各页签能力，再按 `VALIDATION.md` 的现场检查项逐条确认。
