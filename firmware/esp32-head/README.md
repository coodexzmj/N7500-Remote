# N7500 ESP32 机头固件 · M1（控制面框架）

按 ICOM IC-2730 使用逻辑做的机头固件第一阶段：**A/B 双行显示 + 主旋钮 MR 调信道 + A/B 切换 + 双守/功率 + PTT 状态**。
音频（μ-law 收发、CODEC、手咪）在 M2；VFO 连续调频在 M3。

## M1 已实现

| 功能 | 行为 | 发送的 `/control` 命令 |
|---|---|---|
| 主旋钮（MR） | 本地滚动预览 MAIN 侧信道，停 150ms 后提交 | 双守：`set_watch_channel`（side=MAIN）；单守：`select` |
| A/B 键 | 切 MAIN 侧 | 双守：`select_tx_vfo`；单守：`select_single_watch` |
| DW 键 | 开关双守候 | `dual_watch` |
| LOW 键 | 当前信道功率 低→中→高 循环 | `power` |
| LOCK 键 | 锁旋钮/按键，PTT 仍可用 | 本地 |
| MUTE 键 | 本地静音标记（M1 无音频输出） | 本地 |
| VFO/MR 键 | M1 仅提示 | 本地 |
| 手咪 PTT | 按下 `ptt_start`，松开 `ptt_stop` | `ptt_start` / `ptt_stop` |
| 登录/重连 | HTTPS 登录换 cookie → WSS `/control`；断线指数退避，自动重登 | — |
| 空闲保活 | 每 15s `ping`；40s 无下行判死并重连 | `ping` |

**PTT 注意**：M1 不发上行音频，服务端 1 秒收不到音频会自动释放 PTT 并报错（`超过 1 秒没有收到麦克风音频` 之类，串口可见）。这是预期行为，用来验证 PTT 状态链路；完整发射在 M2。

## 屏幕与按键

- 320×240 横屏，顶栏：`N1 ONLINE / N1 GW-- / N1 OFFLINE` + 模式/双守/TX/LOCK/MUTE/WiFi 状态。
- A/B 两行：MAIN 侧深蓝高亮 + `MAIN`，另一侧 `SUB`；大字 7 位频率（MHz）、`CH xx`、信道名（仅 ASCII，中文名留空）、`PWR L/M/H`。
- 标签：`TX`（红）、`RX`（绿）、`SPLIT`（收发异频）、`SET`（旋钮预览待提交，黄色）、`EMPTY`。
- 旋钮预览时频率变黄并带 `*`；服务端确认后恢复白色。
- 底部一行英文提示。**M1 未内嵌中文字库**，服务端中文消息会显示 `[SERVER MSG - SEE SERIAL]`，完整内容在串口监视器输出。

## 接线（默认引脚，见 `include/board_config.h`）

| 功能 | GPIO |
|---|---|
| ST7789 SCLK / MOSI / CS / DC / RST / BL | 18 / 23 / 5 / 16 / 17 / 4 |
| EC11 A / B / 按压 | 32 / 33 / 25 |
| A/B / VFO / LOW / DW / LOCK / MUTE 键 | 26 / 27 / 14 / 12 / 13 / 22 |
| 手咪 PTT（按下接地） | 19 |

所有按键/PTT 均为「按下接地」并启用内部上拉；EC11 公共端接地。ST7789 用硬件 SPI（默认 VSPI）。

## 构建与烧录

```bash
cp include/head_config.example.h include/head_config.h   # 填写 WiFi / N1 地址 / 机头账号
pio run -e esp32dev            # 编译
pio run -e esp32dev -t upload  # 烧录
pio device monitor             # 115200 串口日志
```

- 平台：`espressif32`（Arduino），建议 ESP32-WROVER（8MB PSRAM 更稳）。
- 依赖：ArduinoJson 7、links2004/WebSockets、Adafruit ST7789/GFX。
- TLS：默认内嵌 ISRG Root X1 校验 Funnel 证书（`include/root_ca.h`）；只有调试自签证书才设 `HEAD_TLS_INSECURE 1`。
- `include/head_config.h` 已被 `.gitignore` 忽略，不会提交凭据。本机已生成一份，填好 WiFi 后即可编译；N1 端已建好 `n7500head` 账号（`ptt + settings`）。
- 默认分区 app 槽 1.25MB，M1 固件占用约 0.99MB（75.5%），Ram 14.7%。M2 加音频后会不够，届时加 `board_build.partitions = huge_app.csv`（3MB app 槽）。
- links2004 WebSockets 单帧上限 15KB；当前 32 信道快照约 8.2KB，信道数增至约 55 条以上会超限，M2 需要服务端提供精简快照或换库。

### 账号要求

M1 会发 `set_watch_channel` / `select` / `select_tx_vfo` / `dual_watch` / `power`，账号必须同时有 `ptt` 和 `settings` 权限。
只有 `ptt` 权限的 `headunit` 账号不够，请让 owner 新建机头账号（如 `n7500head`，`ptt=true, settings=true`）。

### 连接方式

- 公网 Funnel：`HEAD_N1_HOST "n7500-n1.tail7f8d52.ts.net"`、`HEAD_N1_PORT 443`、`HEAD_N1_TLS 1`。任何能上网的 WiFi 都可用。
- Tailnet / 局域网：`HEAD_N1_HOST "100.95.34.43"`（或局域网 IP）、`HEAD_N1_PORT 8081`、`HEAD_N1_TLS 0`。ESP32 需能直达该地址（同 LAN 或路由器已入 tailnet）。
- 只有 N1 `.env` 里写回了 `TUNNEL_KEY` 时才需要填 `HEAD_TUNNEL_KEY`，当前为空。

## 目录

```
firmware/esp32-head/
├── platformio.ini
├── include/
│   ├── board_config.h          # 引脚/时序
│   ├── head_config.example.h   # 配置模板
│   ├── root_ca.h               # ISRG Root X1
│   ├── head_types.h            # 快照/频道数据模型
│   ├── protocol.h              # 消息解析与命令构造
│   ├── head_state.h            # 纯逻辑状态机
│   ├── inputs.h / display.h / net_client.h
├── src/                        # 对应实现 + main.cpp
├── tools/mock_n1.py            # 桌面模拟 N1 控制面（无电台联调）
├── docs/                       # 制作包：硬件清单与接线图、外壳设计图、淘宝采购清单、洞洞板图解
│   └── 图解/                   # 3 张洞洞板接线图解（SVG + PNG）
├── enclosure/                  # 参数化外壳建模脚本、STL、预览图（RJ-45 直插版）
└── wokwi/                      # Wokwi 在线仿真工程（ILI9341 替代屏，按需复制 head_config.h）
```

- 外壳/采购/接线文档见 [`docs/README.md`](docs/README.md)。
- Wokwi 在线仿真见 [`wokwi/README.md`](wokwi/README.md)（免费公共网关只用于验证，**不要填真实密码**）。

## 桌面模拟联调（不接电台）

```bash
python tools/mock_n1.py --port 8081
# head_config.h 指向电脑局域网 IP:8081，HEAD_N1_TLS 0，账号任意（mock 不校验密码）
```

Mock 会发送一份双守候快照并响应上述命令，日志打印 ESP32 发来的每条 JSON，可用于验证按键/旋钮/重连逻辑。

## M1 限制

- 无音频收发、无 SQL/VOL 旋钮、无菜单、无 VFO 调频、无中文字库。
- `set_watch_channel` / `select` 等写电台操作需要 1–4 秒回读；期间按键被忽略，界面底部有提示。
- 旋钮一次只提交一个信道操作，等待回读完成后才能提交下一次；转太快会以最后一次预览为准。
