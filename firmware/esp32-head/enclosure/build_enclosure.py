# -*- coding: utf-8 -*-
"""
N7500 ESP32 机头外壳 —— 参数化建模脚本
依赖: pip install manifold3d trimesh numpy pillow
运行: python build_enclosure.py
输出: stl/front_shell.stl  stl/back_shell.stl  stl/knob.stl
      preview_assembly.png  preview_open.png

坐标系(mm): 前面板平面 X(0..W) 宽, Y(0..H) 高, Z 厚度。
打印朝向: front_shell / back_shell 各自以外表面贴热床 (z=0 为外表面)。
"""
import math, os
import numpy as np
import manifold3d as m3
import trimesh

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stl")
os.makedirs(OUT, exist_ok=True)

# ======================= 参数（改这里即可适配你的板子） =======================
W, H = 168.0, 96.0          # 外壳 宽 × 高
T = 2.4                     # 壁厚
R_OUT = 5.0                 # 外轮廓圆角
FRONT_D = 13.0              # 前壳深度
BACK_D = 21.0               # 后壳深度  总厚 = FRONT_D + BACK_D = 34

# --- ST7789 2.4" 模块 (PCB 78×43, 视窗 49×37) ---
SCR_CX, SCR_CY = 64.0, 63.0
SCR_PCB_W, SCR_PCB_H = 78.0, 43.0
SCR_RECESS = 4.0            # 模块沉入深度 (PCB 1.6 + LCD 2.4)
SCR_WIN_W, SCR_WIN_H = 54.0, 40.0

# --- EC11 旋转编码器 ---
ENC_CX, ENC_CY = 137.0, 60.0
ENC_HOLE_D = 7.4
ENC_WELL_D, ENC_WELL_H = 16.0, 1.5   # 旋钮底部浅沉台

# --- 6 个轻触按键 ---
KEY_COLS = (46.0, 70.0, 94.0)
KEY_ROWS = (30.0, 13.0)
KEY_HOLE_D = 6.8

# --- 扬声器格栅（M2 外放，可留空） ---
SPK_CX, SPK_CY = 137.0, 24.0
SPK_HOLE_D = 1.8

# --- RJ-45 8P8C 手咪母座开孔（顶面） / USB 开口（底面） ---
# HM-75 有线手咪水晶头直插，不剪线；开孔按常见 8P8C 直角母座 ~16.0×13.6mm 留余量
# 实物到手后按母座 datasheet 微调 RJ45_W / RJ45_H
RJ45_X = 145.0
RJ45_W, RJ45_H = 16.4, 14.0
RJ45_Z = BACK_D * 0.45
USB_X0, USB_X1 = 21.0, 35.0
USB_Z0, USB_Z1 = 5.5, 12.5

# --- 螺丝（M3 自攻，前壳沉头 + 后壳长柱） ---
SCREW_INSET = 7.0           # 螺丝中心距边
SCREW_HOLE_D = 3.3
CBORE_D, CBORE_H = 6.4, 1.4
BOSS_D = 8.0
BOSS_PILOT_D = 2.7
BOSS_PILOT_DEPTH = 10.0

# --- ESP32 开发板托柱（后壳内，板 53×28 竖放，USB 朝底面） ---
ESP_BOSS = [(18.0, 12.0), (38.0, 12.0), (18.0, 50.0), (38.0, 50.0)]
ESP_BOSS_D, ESP_BOSS_H = 6.0, 5.0

# --- 旋钮帽 ---
KNOB_D, KNOB_H = 18.0, 13.0
KNOB_SHAFT_D = 6.15

# ======================= 基础几何 =======================
def rr_pts(x0, y0, x1, y1, r, n=8):
    """圆角矩形轮廓点(逆时针)"""
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    if r <= 0.01:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    cs = [(x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)]
    pts = []
    for cx, cy, a0 in cs:
        for i in range(n + 1):
            a = math.radians(a0 + 90.0 * i / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts

def prism(pts, z0, z1):
    return m3.CrossSection([pts]).extrude(z1 - z0).translate((0.0, 0.0, z0))

def rbox(x0, y0, x1, y1, r, z0, z1):
    return prism(rr_pts(x0, y0, x1, y1, r), z0, z1)

def cyl(cx, cy, r, z0, z1, seg=40):
    return m3.Manifold.cylinder(z1 - z0, r, r, seg).translate((cx, cy, z0))

def circle_pts(cx, cy, r, seg=40):
    return [(cx + r * math.cos(2 * math.pi * i / seg), cy + r * math.sin(2 * math.pi * i / seg)) for i in range(seg)]

# ======================= 前壳 =======================
def build_front():
    outer = rbox(0, 0, W, H, R_OUT, 0, FRONT_D)
    cavity = rbox(T, T, W - T, H - T, 2.0, T, FRONT_D + 1.0)
    s = outer - cavity

    cut = None
    # 屏幕视窗 + 模块沉台
    win = rbox(SCR_CX - SCR_WIN_W / 2, SCR_CY - SCR_WIN_H / 2, SCR_CX + SCR_WIN_W / 2, SCR_CY + SCR_WIN_H / 2, 2.0, -1, T + 1)
    rec = rbox(SCR_CX - SCR_PCB_W / 2 - 0.4, SCR_CY - SCR_PCB_H / 2 - 0.4, SCR_CX + SCR_PCB_W / 2 + 0.4, SCR_CY + SCR_PCB_H / 2 + 0.4, 2.5, -1, SCR_RECESS)
    cut = win + rec

    # 编码器：通孔 + 旋钮浅沉台
    cut = cut + cyl(ENC_CX, ENC_CY, ENC_HOLE_D / 2, -1, T + 1)
    cut = cut + cyl(ENC_CX, ENC_CY, ENC_WELL_D / 2, -1, ENC_WELL_H)

    # 6 个按键孔
    for y in KEY_ROWS:
        for x in KEY_COLS:
            cut = cut + cyl(x, y, KEY_HOLE_D / 2, -1, T + 1)

    # 扬声器格栅
    holes = [(0, 0)] + [(5 * math.cos(math.radians(a)), 5 * math.sin(math.radians(a))) for a in range(0, 360, 60)] \
            + [(10 * math.cos(math.radians(a + 30)), 10 * math.sin(math.radians(a + 30))) for a in range(0, 360, 60)]
    for dx, dy in holes:
        cut = cut + cyl(SPK_CX + dx, SPK_CY + dy, SPK_HOLE_D / 2, -1, T + 1)

    # 四角沉头螺丝孔
    corners = [(SCREW_INSET, SCREW_INSET), (W - SCREW_INSET, SCREW_INSET),
               (SCREW_INSET, H - SCREW_INSET), (W - SCREW_INSET, H - SCREW_INSET)]
    for cx, cy in corners:
        cut = cut + cyl(cx, cy, SCREW_HOLE_D / 2, -1, T + 1)
        cut = cut + cyl(cx, cy, CBORE_D / 2, -1, CBORE_H)

    return s - cut

# ======================= 后壳 =======================
def build_back():
    outer = rbox(0, 0, W, H, R_OUT, 0, BACK_D)
    cavity = rbox(T, T, W - T, H - T, 2.0, T, BACK_D + 1.0)
    s = outer - cavity

    cut = m3.Manifold.cube((0.01, 0.01, 0.01)).translate((-50.0, -50.0, -50.0))
    # 四角螺丝柱（贴后壳四角内壁，顶到前壳内表面）
    boss_top = BACK_D + FRONT_D - T - 0.4     # 31.2
    for cx, cy in [(SCREW_INSET, SCREW_INSET), (W - SCREW_INSET, SCREW_INSET),
                   (SCREW_INSET, H - SCREW_INSET), (W - SCREW_INSET, H - SCREW_INSET)]:
        b = cyl(cx, cy, BOSS_D / 2, T, boss_top)
        s = s + b
        cut = cut + cyl(cx, cy, SCREW_HOLE_D / 2 + 0.05, T - 0.5, T + 2.2)       # 过孔段
        cut = cut + cyl(cx, cy, BOSS_PILOT_D / 2, boss_top - BOSS_PILOT_DEPTH, boss_top + 1)

    # ESP32 托柱
    for cx, cy in ESP_BOSS:
        s = s + cyl(cx, cy, ESP_BOSS_D / 2, T, T + ESP_BOSS_H)

    # 顶壁 RJ-45 母座方孔（截面在 XZ 平面，沿 Y 贯穿顶壁）
    rj = prism(rr_pts(RJ45_X - RJ45_W / 2, RJ45_Z - RJ45_H / 2,
                      RJ45_X + RJ45_W / 2, RJ45_Z + RJ45_H / 2, 0.8),
               -1, T + 1).rotate((90, 0, 0))
    bb = rj.bounding_box()
    rj = rj.translate((0.0, H - T / 2 - (bb[1] + bb[4]) / 2, 0.0))
    cut = cut + rj

    # 底壁 USB 开口
    usb = rbox(USB_X0, -1, USB_X1, T + 1, 1.0, USB_Z0, USB_Z1)
    cut = cut + usb

    # 背面散热槽（6 条）
    for i in range(6):
        x = 112.0 + i * 8.0
        cut = cut + rbox(x, 44.0, x + 4.0, 78.0, 1.8, -1, T + 1)

    return s - cut

# ======================= 旋钮帽 =======================
def build_knob():
    body = cyl(0, 0, KNOB_D / 2, 0, KNOB_H, 64)
    # 侧壁防滑竖槽
    for i in range(12):
        a = 2 * math.pi * i / 12
        g = cyl(KNOB_D / 2 * math.cos(a), KNOB_D / 2 * math.sin(a), 1.1, 1.5, KNOB_H - 1.5, 20)
        body = body - g
    # 顶部指示线
    body = body - rbox(-0.7, 0, 0.7, KNOB_D / 2 - 0.8, 0.5, KNOB_H - 1.2, KNOB_H + 1)
    # 轴孔（带 D 形平边）
    hole = cyl(0, 0, KNOB_SHAFT_D / 2, -1, KNOB_H - 1.0, 48)
    flat = m3.Manifold.cube((4.0, 10.0, KNOB_H + 2.0)).translate((2.45, -5.0, -1.0))
    body = body - (hole + flat)
    return body

# ======================= 导出 =======================
def to_mesh(m):
    mm = m.to_mesh()
    v = np.asarray(mm.vert_properties, dtype=np.float64)[:, :3]
    f = np.asarray(mm.tri_verts, dtype=np.int64)
    return v, f

def export(m, name):
    v, f = to_mesh(m)
    tm = trimesh.Trimesh(vertices=v, faces=f, process=False)
    path = os.path.join(OUT, name)
    tm.export(path)
    print(f"{name}: {len(f)} tris, bbox={np.round(tm.bounds, 1).tolist()}, vol={tm.volume/1000:.1f} cm3")
    return tm

# ======================= 软件渲染预览 =======================
def render(parts, path, size=(1200, 800), az=32, el=26, scale=None, origin=None):
    a, e = math.radians(az), math.radians(el)
    right = np.array([math.cos(a), -math.sin(a), 0.0])
    up = np.array([-math.sin(a) * math.sin(e), -math.cos(a) * math.sin(e), math.cos(e)])
    fwd = np.array([math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)])
    L = np.array([0.35, -0.55, 0.75]); L /= np.linalg.norm(L)

    allu = np.concatenate([v @ right for v, f, c in parts])
    allw = np.concatenate([v @ up for v, f, c in parts])
    if scale is None:
        scale = min((size[0] - 90) / (allu.max() - allu.min()), (size[1] - 90) / (allw.max() - allw.min()))
    if origin is None:
        origin = (size[0] / 2 - scale * (allu.max() + allu.min()) / 2,
                  size[1] / 2 + scale * (allw.max() + allw.min()) / 2)

    polys = []
    for v, f, col in parts:
        u = v @ right; w = v @ up; d = v @ fwd
        tri = v[f]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        ln = np.linalg.norm(n, axis=1, keepdims=True); ln[ln == 0] = 1
        n = n / ln
        shade = 0.42 + 0.58 * np.clip(n @ L, 0, 1)
        shade = np.clip(shade + 0.10 * np.clip(n @ fwd, 0, 1), 0, 1)
        # 背面剔除（封闭实体，去掉朝后的面可避免画家算法穿插）
        keep = (n @ fwd) > -0.02
        for i in np.nonzero(keep)[0]:
            z = d[f[i]].mean()
            polys.append((z, [(origin[0] + u[j] * scale, origin[1] - w[j] * scale) for j in f[i]],
                          tuple(int(min(255, c * shade[i] * 1.25)) for c in col)))
    polys.sort(key=lambda p: p[0])
    from PIL import Image, ImageDraw
    img = Image.new("RGB", size, (13, 17, 23))
    dr = ImageDraw.Draw(img)
    for _, pts, col in polys:
        dr.polygon(pts, fill=col)
    img.save(path)
    print("preview ->", path)

def assemble_parts(front, back, knob):
    def xf(m, fn):
        mm = m.to_mesh()
        v = np.asarray(mm.vert_properties, dtype=np.float64)[:, :3].copy()
        v = fn(v)
        return v, np.asarray(mm.tri_verts, dtype=np.int64)
    # 前壳翻转：z' = FRONT_D + BACK_D - z, y' = H - y
    fv = xf(front, lambda v: np.column_stack([v[:, 0], H - v[:, 1], FRONT_D + BACK_D - v[:, 2]]))
    bv = xf(back, lambda v: v)
    kv = xf(knob, lambda v: v + np.array([ENC_CX, ENC_CY, FRONT_D + BACK_D - 2.0]))
    return [(bv[0], bv[1], (58, 84, 106)), (fv[0], fv[1], (56, 132, 176)), (kv[0], kv[1], (245, 158, 11))]

if __name__ == "__main__":
    front = build_front()
    back = build_back()
    knob = build_knob()
    export(front, "front_shell.stl")
    export(back, "back_shell.stl")
    export(knob, "knob.stl")

    here = os.path.dirname(os.path.abspath(__file__))
    cam = assemble_parts(front, back, knob)
    render(cam, os.path.join(here, "preview_assembly.png"), size=(1100, 760), az=-32, el=24)
    render(cam, os.path.join(here, "preview_back.png"), size=(1100, 760), az=148, el=-26)
    # 分件平铺：后壳 + 前壳（展示内腔）
    def raw(m, dx=0.0, dy=0.0):
        mm = m.to_mesh()
        v = np.asarray(mm.vert_properties, dtype=np.float64)[:, :3].copy()
        v[:, 0] += dx; v[:, 1] += dy
        return v, np.asarray(mm.tri_verts, dtype=np.int64)
    rf = raw(front, 0, 0); rb = raw(back, 190, 0); rk = raw(knob, 330, 0)
    render([(rf[0], rf[1], (56, 150, 200)), (rb[0], rb[1], (74, 104, 128)), (rk[0], rk[1], (245, 158, 11))],
           os.path.join(here, "preview_open.png"), size=(1400, 700), az=-24, el=42)
