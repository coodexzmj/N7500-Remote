# N7500 ESP32 机头 M1 · Wokwi 在线仿真项目

浏览器里拼好接线、跑真实 M1 固件、操作旋钮/按键/PTT，无需先买元件。

## 1. 打开方式

1. 打开 https://wokwi.com/projects/new/esp32 （Arduino-ESP32 模板，板子选 **ESP32 DevKit v1 / ESP32 DevKitC V4**）。
2. 先复制一份本地配置（`head_config.h` 已被 `.gitignore` 忽略，仓库里只提供空白模板 `head_config.example.h`）：
   ```bash
   cp head_config.example.h head_config.h
   ```
   需要连真实 Funnel 时再在 `head_config.h` 填 `HEAD_N1_PASS`；只验证界面/按键可保持留空。
3. 把本目录所有文件拖进左侧代码区（或用「+」逐个新建同名文件粘贴）：
   - `diagram.json`（接线图，覆盖默认内容）
   - `libraries.txt`（依赖库）
   - `sketch.ino`（主程序）
   - 其余 `.cpp` / `.h`（与固件同名的 12 个文件）
4. 点绿色 **Start Simulation**。

## 2. 能验证什么

| 项目 | 说明 |
|---|---|
| 接线 | 按 `board_config.h` 一一对应，点击元件可看连线 |
| 显示 | 虚拟 ILI9341 240×320 横屏，UI 布局与真实 ST7789 版一致 |
| 旋钮 / 按键 | 鼠标转 KY-040、点 7 个按键，串口看 `[ws] >>` 命令 |
| 网络 | 免费公共网关可直连公网 Funnel `https://n7500-n1.tail7f8d52.ts.net`；在 `head_config.h` 填 `HEAD_N1_PASS` 后即可实测登录 + `/control` WS |
| 串口 | 点底部 Serial Monitor 看 `[net]` / `[ws]` / `[link]` 日志 |

## 3. 与真实硬件的差异（必须知道）

- **屏**：Wokwi 无 ST7789 部件，用 `wokwi-ili9341` + `Adafruit_ILI9341`；`display.cpp` 已改 3 行适配。真实硬件仍用 `Adafruit_ST7789`，不要把这个 `display.cpp` 烧到实机。
- **WiFi**：仿真固定 `Wokwi-GUEST`（无密码），与真实 WiFi 配置无关。
- **公共网关**：流量经 Wokwi 云端且会被监控，**不要填重要密码**；要连本机 `mock_n1.py` 需付费 Private Gateway（用 `http://host.wokwi.internal:8081` 并把 `HEAD_N1_TLS` 改 0）。
- **I2S / 音频**：ESP32 经典版 I2S 在 Wokwi 仅部分实现，M2 音频必须实机验证。
- **TLS**：若公共网关代理导致证书校验失败，把 `HEAD_TLS_INSECURE` 临时改 1（仅仿真）。

## 4. 引脚对照（与 `board_config.h` 一致）

| ESP32 GPIO | 元件 |
|---|---|
| 18 / 23 / 5 / 16 / 17 / 4 | TFT SCK / MOSI / CS / DC / RST / BL |
| 32 / 33 / 25 | EC11 A / B / SW |
| 26 / 27 / 14 / 12 / 13 / 22 | A/B、VFO/MR、LOW、DW、LOCK、MUTE（按下接地） |
| 19 | 手咪 PTT（按下接地） |
