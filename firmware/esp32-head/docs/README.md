# N7500 ESP32 机头 · 制作包

打包日期：2026-12-22 ｜ 阶段：M1（控制面框架，已编译验证，未实机烧录）
更新：2026-12-24 改为 RJ-45 直插版（原装 HM-75 水晶头不剪线，8 针全引出 + 8V 升压预留；B 档 ¥246 / C 档 ¥316），详见三份 HTML 与 `enclosure/build_enclosure.py`。
补充：2026-12-24 增加 `wokwi/` 在线仿真工程与 `docs/图解/` 洞洞板图解；完整进展与交接见仓库 `docs/交接说明-2026-12-27.md`。

## 目录

```
01-文档/
  N7500-ESP32机头-硬件清单与接线图.html   # BOM、成本、SVG 接线图、引脚表、装配
  N7500-ESP32机头-外壳设计图.html         # 3D 预览、尺寸表、切片与装配
  N7500-ESP32机头-淘宝采购清单.html       # 5 家店分组、型号/搜索词/参考价
  交接说明-机头设计-2026-12-22.md         # 设计决策、踩坑、下一步 M2
02-固件/firmware/esp32-head/
  platformio.ini / include/ / src/ / tools/mock_n1.py / README.md
03-外壳/
  build_enclosure.py / gen_doc.py / stl/*.stl / preview_*.png
```

## 快速开始（M1）

1. 读 `01-文档/…接线图.html` 按图接线，准备硬件（成本 ¥117 起）。
2. 复制 `02-固件/firmware/esp32-head/include/head_config.example.h` 为 `head_config.h`，填 WiFi SSID/密码（N1 Funnel 主机与 `n7500head` 账号已在模板示例中，凭据请向 N1 管理端确认）。
3. 编译/烧录：
   ```bash
   pio run -e esp32dev
   pio run -e esp32dev -t upload
   ```
4. 无电台联调：`python tools/mock_n1.py --port 8081`，`head_config.h` 指向电脑局域网 IP:8081、`HEAD_N1_TLS 0`。
5. 外壳打印：把 `03-外壳/stl/*.stl` 发 3D 打印（0.2mm、3 圈壁、15–20% 填充、无支撑）；**先核对实物屏/开发板尺寸**，不符则改 `build_enclosure.py` 参数重跑。

## 注意

- 包内**不含** `head_config.h`（含 WiFi/账号）、`.pio` 构建缓存。
- M2（音频：MAX9814 + PCM5102A/MAX98357 + 手咪 μ-law 16k/20ms）与 M3（VFO、中文）尚未实现，计划见交接说明第 5 节。
- 4G（Air780E）建议 M2 稳定后再上，当前用手机热点走 Funnel 域名。
