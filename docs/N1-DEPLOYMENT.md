# 在 N1 上部署 N7500 Remote

> **术语：本文的 N1 就是那台「安卓设备」。** 网关应用与服务端装在同一台机器上，通过 `127.0.0.1:8081` 互连；
> 面向使用者的说明统一写作「安卓设备」（见 `INSTALL.md` / `FEATURES.md`）。
> 本文保留早期“手机网关 + N1 服务器”两台机器的写法用于参考或降级场景；单机部署时把两者视为同一台设备即可。

本文把 N1 作为**常驻服务器**，而不是把本机电脑作为入口。完整链路仍是：

```text
N7500 电台 ←蓝牙→ 安卓网关手机 ←WSS/Tailscale→ N1 ←HTTPS/Tailscale→ 浏览器
```

下面的路径按 `/opt/n7500` 写成。你可以改用别的目录，但要同步修改 `.env`、`deploy/n7500.service` 和权限。

## 1. 准备 N1

建议使用 64 位 Linux、Python 3.10 以上和 systemd。N1 常见 Armbian 环境可先安装：

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git rsync
python3 --version
```

如果 PyAV 没有匹配的 ARM64 wheel，再按 PyAV 的构建文档安装 FFmpeg 开发库和编译依赖；优先使用预编译 wheel，避免在低性能 N1 上长时间编译。

## 2. 建立服务账号和目录

```bash
sudo useradd --system --user-group   --home-dir /opt/n7500   --shell /usr/sbin/nologin n7500
sudo install -d -o n7500 -g n7500 /opt/n7500 /opt/n7500/data
```

如果账号已存在，无需重复创建。

## 3. 安装服务端源码

把 GitHub 仓库克隆到临时目录，只把 `server/` 安装到 `/opt/n7500`：

```bash
rm -rf /tmp/N7500-Remote
git clone https://github.com/coodexzmj/N7500-Remote.git /tmp/N7500-Remote
sudo rsync -a --exclude data/ --exclude .venv/ --exclude .env /tmp/N7500-Remote/server/ /opt/n7500/
if [ ! -f /opt/n7500/.env ]; then
  sudo install -o n7500 -g n7500 -m 0600 /tmp/N7500-Remote/.env.example /opt/n7500/.env
fi
sudo chown -R n7500:n7500 /opt/n7500
```

上面的 `.env.example` 位于仓库根目录，不在 `server/` 子目录中。仅在首次部署时创建 `.env`；已有配置不要覆盖。

不要给这条更新命令加 `--delete`，否则可能删除现有虚拟环境；数据目录、`.env` 和 `.venv` 已通过排除规则保护。

创建虚拟环境并安装依赖：

```bash
sudo -u n7500 python3 -m venv /opt/n7500/.venv
sudo -u n7500 /opt/n7500/.venv/bin/pip install --no-cache-dir -r /opt/n7500/requirements.txt

### 安装 SenseVoice 语音识别模型

`requirements.txt` 已包含 `sherpa-onnx==2.0.2`。pip 安装 Python 组件后，还需要把 SenseVoice 模型包解压到数据目录；模型文件较大，**不要提交到 Git，也不要上传到 GitHub Release**。

推荐目录：

```text
/opt/n7500/data/sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/
```

目录内至少包含：

```text
model.int8.onnx
tokens.txt
```

服务端会自动在 `DATA_DIR/sensevoice` 和 `DATA_DIR/sherpa-onnx-sense-voice` 下查找模型。自定义路径时可设置：

```dotenv
ASR_ENGINE=auto
SENSEVOICE_MODEL_PATH=/opt/n7500/data/sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17
SENSEVOICE_THREADS=3
SENSEVOICE_LANGUAGE=zh
```

- `ASR_ENGINE=auto`：优先 SenseVoice，模型不可用时回退 Vosk。
- `SENSEVOICE_THREADS=3`：N1 推荐默认值；最高可设 4，但会占满四核，可能影响网页、音频和蓝牙网关。
- `SENSEVOICE_LANGUAGE=zh`：生产固定中文，不要改成自动语种；短无线电片段可能被误判成其他语种。
- Vosk 仍建议保留，路径为 `DATA_DIR/vosk/vosk-model-small-cn-0.22`，作为模型缺失时的回退。

如果使用仓库提供的 N1 定制启动脚本，它可能用固定环境启动服务；此时要修改启动脚本，让上述变量实际传入进程，或者直接使用文档给出的 `ASR_ENGINE=auto`、`SENSEVOICE_THREADS=3`、`SENSEVOICE_LANGUAGE=zh` 默认值。
```

## 4. 编辑本机配置

首次安装时，第 3 节已经把仓库根目录的 `.env.example` 安装为 `/opt/n7500/.env`；如果该文件已经存在，保留并直接编辑：

```bash
sudo -u n7500 chmod 600 /opt/n7500/.env
sudo -u n7500 nano /opt/n7500/.env
```

必须修改：

- `LAN_URL`：写成你的 N1 局域网地址，例如 `http://你的N1局域网地址:8081`。不要使用真实密钥和本机专用地址做公开示例。
- `GATEWAY_TOKEN`：给安卓网关使用，6～32 位，无空白。
- `CONTROL_TOKEN`：首次启动建立 owner 账号时用的密码，6～32 位，无空白；
  之后网页改用「用户名 + 密码」登录，账号存在 `DATA_DIR/users.json`。
- `PORT=8081`：原生 N1 部署建议保持 `8081`。
- `DATA_DIR=/opt/n7500/data`。
- `ENV_FILE=/opt/n7500/.env`：网页修改控制台密钥和发射开关时写这份文件。
- `TAILSCALE_BIN`、`TAILSCALE_SOCKET`：改成 N1 上 Tailscale 的真实安装路径。

纯 HTTP 内网控制可使用：

```dotenv
SECURE_COOKIE=false
```

当所有浏览器入口都只通过 HTTPS/Tailscale 访问时，建议改成：

```dotenv
SECURE_COOKIE=true
```

生成随机密钥示例（在 N1 本机运行，不要把输出发到公开 Issue）：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(16))'
```

执行两次，分别填入 `GATEWAY_TOKEN` 和 `CONTROL_TOKEN`，并限制 `.env` 权限为 `600`。

## 5. 首次前台启动

先用前台运行观察错误：

```bash
sudo -u n7500 sh -c 'cd /opt/n7500 && set -a && . ./.env && set +a && exec .venv/bin/python app.py'
```

然后用局域网浏览器打开：

```text
http://你的N1局域网地址:8081
```

用户名 `admin`、密码 `CONTROL_TOKEN` 登录（登录后请改密）。只有服务端、网页和电台状态都正常后，再安装 systemd。

如果在浏览器中修改控制台密钥或发射开关，服务必须有权限写入 `ENV_FILE`。推荐保持 `.env` 和 `/opt/n7500/data` 属于 `n7500`。

## 6. 安装 systemd 服务

仓库中的 `deploy/n7500.service` 是模板：

```bash
sudo install -m 0644 /tmp/N7500-Remote/deploy/n7500.service /etc/systemd/system/n7500.service
sudo systemctl daemon-reload
sudo systemctl enable --now n7500
sudo systemctl status n7500
sudo journalctl -u n7500 -n 50 --no-pager
```

查看日志时不要粘贴真实密钥、Tailscale 登录链接、IP 或录音内容到公开页面。

## 7. 配置 Tailscale 私有入口

本项目只使用 Tailscale 的私有 Tailnet 和 **Serve**，不使用 Funnel。

1. 在 N1 安装 Tailscale，并保证服务运行。

   官方包通常使用：

   ```text
   TAILSCALE_BIN=/usr/bin/tailscale
   TAILSCALE_SOCKET=/run/tailscale/tailscaled.sock
   ```

   如果你把 Tailscale 放在自定义目录，则按实际路径修改。网页显示“Tailscale CLI 未安装”或“服务未运行”时，优先检查这两个路径和 `tailscaled` 状态。

2. 确认 N7500 服务账号能查询 Tailscale：

   ```bash
   sudo -u n7500 /usr/bin/tailscale --socket=/run/tailscale/tailscaled.sock status
   ```

   若提示权限不足，需要对 socket 或相关服务组做最小权限配置，不要为了省事把整个服务永久改成 root。

3. 登录 N1 网页，在“Tailscale”卡片完成登录授权。

4. 保持：

   ```dotenv
   TAILSCALE_SERVE_TARGET=http://127.0.0.1:8081
   ```

5. 在网页启用 Serve。等价命令行是：

   ```bash
   tailscale serve --bg --https=443 --yes http://127.0.0.1:8081
   ```

6. 在 iPhone 和电脑安装 Tailscale，登录同一个 Tailnet，使用网页显示的 `https://...ts.net` 地址访问。

不要执行：

```bash
tailscale funnel ...
```

也不要在路由器把 8081、443 或 Tailscale 管理接口映射到公网。

## 8. 安装安卓网关

在另一台安卓手机上：

1. 安装 Android SDK 35 / JDK 17 的构建环境。
2. 从当前源码构建：

   ```bash
   cd android
   ./gradlew assembleDebug
   ```

3. 在系统设置中配对 N7500，并退出 HT 等占用蓝牙电台的应用。
4. 打开网关，填写：

   ```text
   wss://你的N1 Tailnet 地址/gateway
   GATEWAY_TOKEN：与 N1 .env 完全一致
   ```

5. 选择蓝牙电台，授予权限，启动前台网关。
6. 保持手机供电和蓝牙开启，并把应用加入电池白名单。

网关只接受 `wss://.../gateway`。不要填写 `http://` 或 `ws://`。

## 9. 首次接收与发射验证

1. 保持：

   ```dotenv
   TX_ENABLED=false
   ```

2. 确认 N1 页面可以看到安卓网关已连接、电台状态可读。
3. 检查接收音频、自动录音、断线重连和多人收听。
4. 在 N1 页面开启真实发射，完成明确确认。
5. 只有确认频率、天线、功率和执照要求后，才由本人手动按 PTT。
6. 测试结束后关闭真实发射；断网、超时和关闭页面都必须释放 PTT。

`TX_ENABLED` 和 `CONTROL_TOKEN` 可以在 N1 页面修改；修改成功后会写入 `ENV_FILE`，重启服务后由 systemd 的 `EnvironmentFile` 重新加载。

## 10. 更新

更新源码前先备份数据：

```bash
sudo tar -C /opt/n7500 -czf /tmp/n7500-data-$(date +%Y%m%d).tar.gz data .env
```

然后重新克隆到临时目录，再用 `rsync` 更新服务端文件、安装依赖并重启：

```bash
sudo systemctl stop n7500
# 重新执行第 3 节的 git clone 和 rsync
sudo -u n7500 /opt/n7500/.venv/bin/pip install --no-cache-dir -r /opt/n7500/requirements.txt
sudo systemctl start n7500
sudo systemctl status n7500
```

不要把 `/opt/n7500/data`、`.env`、录音 WAV 或备份目录提交到 Git。

## 11. 常见问题

### “服务器拒绝连接”或“控制密钥不正确”

- 检查两个密钥长度是否都在 6～32 位之间，且没有空格、换行。
- 检查是否仍然使用 `.env.example` 的 `REPLACE_...` 占位值。服务会拒绝这种占位值。
- 修改 `.env` 后要重启服务，让 systemd 重新加载配置。
- 安卓网关使用 `GATEWAY_TOKEN`，网页登录使用 `CONTROL_TOKEN`，不要混淆。

### 网页不能打开麦克风

- `http://局域网地址` 不是浏览器允许麦克风的安全上下文。
- 使用 Tailscale 的 `https://...ts.net` 地址，或配置受信任证书的本地 HTTPS 反向代理。
- 在 N1 本机调试时，`localhost`/`127.0.0.1` 通常被浏览器视为安全上下文。
- 检查 iPhone 是否允许 Safari 使用麦克风，并检查网页是否处于静音或锁屏状态。

### Tailscale 显示未安装或未运行

- 核对 `TAILSCALE_BIN` 和 `TAILSCALE_SOCKET` 是否为实际路径。
- 检查 `sudo systemctl status tailscaled`。
- 检查 N7500 服务账号是否有 socket 访问权限。
- 登录链接是一次性凭据，不要公开粘贴。

### 网关显示未连接

- 地址必须是 `wss://.../gateway`，不能是 HTTP。
- 检查 N1 Serve 是否启用，以及手机是否能访问 Tailnet。
- 核对 N1 的 `GATEWAY_TOKEN` 和安卓网关中填写的密钥。
- 同一时间只允许一个安卓网关连接到电台；先停止旧网关再启动新网关。

### 能连接但听不到声音

- 先看 N1 页面的“收到声音”和“播放进度”。网络连接正常但音频包为 0，通常是静噪未打开或无人发言。
- 检查手机媒体音量、静音拨片、蓝牙耳机和锁屏策略。
- Tailscale HTTPS 是推荐入口；普通 HTTP 局域网入口可能限制浏览器音频上下文和麦克风权限。
- 当前发布记录中，iPhone 真实人耳闭环仍待复验；详见仓库的 `VALIDATION.md`。

## Docker 说明

仓库中的 `compose.yaml`、`deploy/Dockerfile` 和 Caddy 配置是辅助部署材料，方便已有域名反向代理的主机试用。

N1 常驻部署优先使用本文的原生 Python + systemd 路径。Docker Compose 的 `.env` 通过 `env_file` 注入容器；如果要让网页中的“修改控制台密钥”和“发射开关”在容器重启后仍然生效，需要额外准备容器内可写且能持久化的 `ENV_FILE` 挂载，并确保 UID 10001 的 `radio` 用户有读写权限。部署前应按自己的环境验证这一点，不要把容器内的写入当作永久保存。
