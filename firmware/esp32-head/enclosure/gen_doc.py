# -*- coding: utf-8 -*-
"""生成外壳设计说明 HTML（内嵌预览 PNG，单文件）。"""
import base64, os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = r"C:\Users\Zhang minjun\WorkBuddy\2026-12-10-14-58-08\N7500-ESP32机头-外壳设计图.html"

imgs = {k: base64.b64encode(open(os.path.join(HERE, k + ".png"), "rb").read()).decode()
        for k in ["preview_assembly", "preview_back", "preview_open"]}

CSS = """
:root{--bg:#0d1117;--panel:#151b24;--line:#2a3442;--txt:#e6edf3;--muted:#8b98a9;--accent:#38bdf8;--amber:#fbbf24}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.65 "Segoe UI","Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:28px 22px 60px}
h1{font-size:23px;margin:0 0 6px;font-weight:650}
.sub{color:var(--muted);font-size:13px;border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:24px}
h2{font-size:17px;margin:32px 0 12px;padding-left:10px;border-left:3px solid var(--accent);font-weight:600}
.preview{background:#0a0e14;border:1px solid var(--line);border-radius:12px;padding:10px;margin-bottom:8px}
.preview img{display:block;width:100%;height:auto;border-radius:6px}
.cap{color:var(--muted);font-size:12px;margin:0 0 18px 4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}
@media(max-width:860px){.grid{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 18px}
.box h3{margin:0 0 8px;font-size:14px;color:var(--muted)}
.box ul,.box ol{margin:0;padding-left:20px} .box li{margin:4px 0}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:13px}
th{background:#1b2330;color:var(--muted);font-weight:600;text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}
td{padding:7px 10px;border-bottom:1px solid #1e2733} tr:last-child td{border-bottom:none}
td.r{text-align:right;font-variant-numeric:tabular-nums}
code{background:#1b2430;border:1px solid var(--line);border-radius:4px;padding:0 5px;font-size:12px;font-family:Consolas,monospace}
.warn{font-size:12.5px;color:#fcd34d;background:#2a2210;border:1px solid #5b4a1f;border-radius:8px;padding:10px 14px;margin-top:12px}
footer{color:var(--muted);font-size:12px;margin-top:36px;border-top:1px solid var(--line);padding-top:14px}
"""

BODY = """
<h1>N7500 ESP32 机头 · 外壳设计图 <span style="font-size:12px;color:var(--accent);border:1px solid var(--line);border-radius:99px;padding:2px 9px;margin-left:6px">M1 结构</span></h1>
<div class="sub">168 × 96 × 34 mm · 两片式（前壳 + 后壳）+ 独立旋钮帽 · 壁厚 2.4 · 外圆角 R5 · M3×12 自攻螺丝 ×4 ｜ 与 <code>firmware/esp32-head/enclosure/build_enclosure.py</code> 同步生成</div>

<h2>装配预览</h2>
<div class="preview"><img src="data:image/png;base64,{preview_assembly}" alt="assembly"></div>
<p class="cap">正面装配图：左上 ST7789 2.4" 视窗（54×40，模块沉入 4mm 齐平），下方 2×3 六键，右侧 EC11 旋钮 + 扬声器格栅，四角沉头螺丝。</p>
<div class="preview"><img src="data:image/png;base64,{preview_back}" alt="back"></div>
<p class="cap">背面：6 条散热槽（112–160mm 区域），后壳四角长螺丝柱穿过前壳内腔顶到前壳内壁。</p>
<div class="preview"><img src="data:image/png;base64,{preview_open}" alt="open"></div>
<p class="cap">分件（左：前壳内腔，中：后壳，右：旋钮帽）：后壳底壁 USB 开口（21–35mm）、顶壁 RJ-45 8P8C 手咪母座方孔（16.4×14.0）、ESP32 四个托柱、四角螺丝柱。</p>

<h2>尺寸与接口</h2>
<table>
<tr><th>项目</th><th>数值</th><th>说明</th></tr>
<tr><td>外形 宽×高×厚</td><td>168 × 96 × 34 mm</td><td>前壳深 13 + 后壳深 21</td></tr>
<tr><td>壁厚 / 外圆角</td><td>2.4 mm / R5</td><td>内腔圆角 R2</td></tr>
<tr><td>屏幕视窗</td><td>54 × 40 mm，中心 (64, 63)</td><td>圆角 R2；模块沉台 78.8 × 43.8 × 深 4.0</td></tr>
<tr><td>旋钮</td><td>Ø7.4 通孔 + Ø16 浅沉台 1.5，中心 (137, 60)</td><td>旋钮帽 Ø18 × 13，轴孔 Ø6.15 + D 形平边</td></tr>
<tr><td>按键孔</td><td>Ø6.8 × 6，列 x=46/70/94，行 y=30/13</td><td>适配 6×6 轻触 + 6mm 圆帽</td></tr>
<tr><td>扬声器格栅</td><td>13 × Ø1.8，中心 (137, 24)</td><td>M2 外放用，暂未装也不影响</td></tr>
<tr><td>USB 开口</td><td>14 × 7 mm，底壁 x 21–35，z 5.5–12.5</td><td>对应 ESP32 开发板竖放、USB 朝底</td></tr>
<tr><td>RJ-45 手咪母座开孔</td><td>16.4 × 14.0 mm，顶壁 x=145，z 2.45–16.45</td><td>直角/卧式 8P8C 母座，热熔胶固定；HM-75 水晶头直插不剪线，内部预留 ~20mm 插入深度（8V 升压模块可放右侧 x 120–140 / y 70–85 空位）</td></tr>
<tr><td>固定</td><td>M3×12 自攻 ×4，四角内缩 7mm</td><td>前壳 Ø3.3 过孔 + Ø6.4 沉头 1.4；后壳长柱 Ø8、预钻 Ø2.7 深 10</td></tr>
<tr><td>ESP32 托柱</td><td>4 × Ø6 高 5，位于 (18,12)(38,12)(18,50)(38,50)</td><td>板 53×28 竖放；用双面胶/扎带固定即可</td></tr>
<tr><td>实体体积</td><td>前 42.2 / 后 64.8 / 旋钮 2.2 cm³</td><td>约 40–50 g 耗材</td></tr>
</table>

<div class="warn"><b>尺寸核对：</b>RJ-45 开孔按常见 8P8C 直角母座 ~16.0×13.6mm 留余量，<b>买好母座后先量实物 datasheet</b>，不符则改 <code>RJ45_W / RJ45_H / RJ45_X</code> 重跑脚本。屏幕沉台按“PCB 78×43、排针在短边”的常见 2.4" ST7789 模块设计；如排针位置或视窗偏置不同，改 <code>SCR_CX/SCR_CY</code> 和 <code>SCR_PCB_W/H</code>。ESP32 托柱按 30-pin 开发板假设，实际请对比板子长度微调 <code>ESP_BOSS</code>。</div>

<h2>打印与装配</h2>
<div class="grid">
<div class="box"><h3>切片设置</h3>
<ul>
<li>材料：PLA 或 PETG；喷嘴 0.4mm，层高 0.2mm</li>
<li>壁厚 3 圈（1.2mm），填充 15–20%（gyroid）</li>
<li>无需支撑：三个 STL 均以 z=0 外表面贴床直接打印</li>
<li>前壳沉台/孔位朝上（STL 当前朝向即正确），后壳开口朝上</li>
<li>旋钮帽 0.12mm 层高更好看，可加 4mm brim</li>
<li>预计时间：前壳 ~1.5h，后壳 ~2.5h，旋钮 ~20min（普通 FDM）</li>
</ul></div>
<div class="box"><h3>装配顺序</h3>
<ol>
<li>先把 TFT 模块装入前壳沉台（背面贴泡棉胶或热熔胶固定），排线穿向腔体。</li>
<li>EC11 用 M7 螺母从前壳内侧锁紧，套上旋钮帽。</li>
<li>6 个轻触按键焊在洞洞板条上，键帽从面板孔穿出，板条用热熔胶固定在面板背面。</li>
<li>ESP32 开发板放在后壳四个托柱上，USB 口对准底壁开口；杜邦线按接线图连到屏幕/编码器/按键/PTT。</li>
<li>RJ-45 8P8C 母座装入后壳顶壁方孔，热熔胶固定；8 针全部引出到洞洞板/排针（pin1/2/4/6 预留测试点，5V→8V 升压位预留）。HM-75 水晶头直接插入，不剪线。</li>
<li>有效接线：pin3 GND、pin5 PTT→GPIO19、pin8 MIC→MAX9814（串 1–10µF 隔直）、pin7 AFOUT→MAX98357 OUT±（BTL 不共地）；首次上电先用万用表确认水晶头 1:1 直通。</li>
<li>合壳：四角 M3×12 自攻螺丝从前脸拧入后壳长柱，先对角轻拧再锁紧。</li>
</ol></div>
</div>

<h2>文件清单</h2>
<table>
<tr><th>文件</th><th>用途</th><th class="r">面数</th></tr>
<tr><td><code>stl/front_shell.stl</code></td><td>前壳（含屏窗/沉台/按键孔/旋钮孔/格栅/沉头孔）</td><td class="r">5176</td></tr>
<tr><td><code>stl/back_shell.stl</code></td><td>后壳（含螺丝柱/ESP32 托柱/USB/RJ-45 方孔/散热槽）</td><td class="r">3884</td></tr>
<tr><td><code>stl/knob.stl</code></td><td>EC11 旋钮帽（Ø18×13，D 形轴孔，带指向线）</td><td class="r">1264</td></tr>
<tr><td><code>build_enclosure.py</code></td><td>参数化建模脚本，改尺寸后一键重出 STL + 预览</td><td class="r">—</td></tr>
<tr><td><code>gen_doc.py</code></td><td>重新生成本 HTML（内嵌预览图）</td><td class="r">—</td></tr>
</table>
<p class="cap" style="margin-top:10px">重新生成：<code>pip install manifold3d trimesh numpy pillow</code> 后运行 <code>python build_enclosure.py</code>。3D 打印外发参考价：约 ¥25–40（PLA，含运费）。</p>

<footer>N7500 ESP32 机头 · 外壳设计图 · 2026-12-24（RJ-45 直插版）· 单文件零依赖，可直接双击打开或打印。</footer>
"""

html = ('<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>N7500 ESP32 机头 · 外壳设计图（M1）</title><style>' + CSS + '</style></head><body><div class="wrap">'
        + BODY.replace('{preview_assembly}', imgs['preview_assembly'])
              .replace('{preview_back}', imgs['preview_back'])
              .replace('{preview_open}', imgs['preview_open'])
        + '</div></body></html>')

open(OUT, 'w', encoding='utf-8').write(html)
print('written', OUT, os.path.getsize(OUT) // 1024, 'KB')
