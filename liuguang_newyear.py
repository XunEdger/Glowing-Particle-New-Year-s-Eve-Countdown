#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
流光跨年 2027 —— 单文件 Python 跨年短片生成器（原创画面 + 原创合成配乐）
============================================================================

直接运行（只需 Python 3.9+）：

    python liuguang_newyear.py

会在当前目录生成  流光跨年2027.mp4 （1920x1080 / 30fps / 24 秒，含配乐）。
脚本只依赖 numpy 和 Pillow；缺依赖时会自动 pip 安装（加 --no-auto-install 关闭）。
编码器按 ffmpeg(imageio-ffmpeg) → OpenCV → GIF 的顺序自动回退。

常用参数：

    python liuguang_newyear.py --out my.mp4 --seed 7 --jobs 4
    python liuguang_newyear.py --still 2.5,8.2,15 --still-dir preview   # 只导出关键帧 PNG
    python liuguang_newyear.py --width 960 --height 544 --fps 24        # 低配快速预览
    python liuguang_newyear.py --year 2028 --bless "愿每一束流光都落在你心之所向"
    python liuguang_newyear.py --brand "你的品牌"                        # 结尾小字署名

画面结构（24 秒）：
    0.0- 4.7s  流光落下，「2026」由流光汇聚而成
    4.7- 8.0s  倒计时 3 · 2 · 1，每次切换有冲击波
    8.0-13.6s  「2027」爆发成形，烟花齐放
   13.6-20.0s  「新年快乐」+ HAPPY NEW YEAR
   18.6-24.0s  祝福语收尾，流光不停，淡出

所有画面元素都是时间的解析函数（无状态），因此可以多进程并行渲染，
同一个 --seed 每次渲染出的画面帧逐字节一致；默认编码参数（不限码率）下
输出的 mp4 也逐字节一致。加 --maxrate 后 x264 的 VBV 与帧线程同时工作，
码率分配依赖线程时序，画面内容不变但文件不再保证逐字节一致。
"""

from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import time
import wave
from dataclasses import dataclass, asdict

# ───────────────────────── 0. 依赖自检（可自动安装） ─────────────────────────
_PKGS = (("numpy", "numpy"), ("PIL", "Pillow"))


def _missing():
    out = []
    for mod, pkg in _PKGS:
        try:
            __import__(mod)
        except Exception:
            out.append(pkg)
    return out


def _bootstrap():
    need = _missing()
    if not need:
        return
    if "--no-auto-install" in sys.argv:
        sys.exit("缺少依赖：%s\n请先执行：%s -m pip install %s"
                 % ("、".join(need), sys.executable, " ".join(need)))
    print("[deps] 缺少 %s，正在自动安装（加 --no-auto-install 可关闭）..." % "、".join(need))
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", *need])
    need = _missing()
    if need:
        sys.exit("依赖安装失败：%s\n请手动执行：%s -m pip install %s"
                 % ("、".join(need), sys.executable, " ".join(need)))


_bootstrap()

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

# ───────────────────────── 1. 可调参数 ─────────────────────────
T_TOTAL = 24.0          # 全片时长（秒），时间线按 24 秒设计
T_OLD = 0.45            # 「旧年」开始汇聚（开场 1 秒内就要有东西看）
T_COUNT = (4.75, 6.0, 7.0)   # 3 / 2 / 1 三个数字的起点
T_NEW = 8.0             # 新年爆发
T_CN = 13.6             # 「新年快乐」开始汇聚
T_EN = 15.0             # 英文副标题出现
T_BLESS = 18.6          # 祝福语出现
T_OUT = 23.0            # 开始淡出
SHELL_TIMES = [8.0, 8.12, 8.26, 8.45, 8.7, 9.0, 9.35, 9.7, 10.1, 10.5, 10.95, 11.4, 11.9, 12.4,
               12.95, 13.5, 14.1, 14.7, 15.3, 15.95, 16.6, 17.3, 18.0, 18.8, 19.6, 20.3, 20.9,
               21.4, 21.8]                                # 烟花爆开时间
SHELL_COLORS = ["gold", "pale", "rose", "cyan", "gold", "rose", "pale", "cyan", "gold", "rose",
                "pale", "gold", "cyan", "rose", "gold", "pale", "rose", "gold", "pale", "cyan",
                "gold", "rose", "pale", "gold", "cyan", "rose", "gold", "pale", "gold"]

PAL = {                  # 调色板（线性 RGB，0~1）
    "gold": (1.00, 0.78, 0.36),
    "pale": (1.00, 0.90, 0.66),
    "rose": (1.00, 0.56, 0.62),
    "cyan": (0.45, 0.85, 1.00),
    "silver": (0.72, 0.82, 1.00),
    "white": (1.00, 0.97, 0.92),
}


@dataclass
class Cfg:
    W: int = 1920
    H: int = 1080
    FPS: int = 30
    SEED: int = 2027
    YEAR: str = "2027"
    OLD_YEAR: str = "2026"
    CN: str = "新年快乐"
    EN: str = "HAPPY NEW YEAR"
    BLESS: str = "愿每一束流光，都落在你心之所向"
    BRAND: str = ""


# ───────────────────────── 2. 小工具 ─────────────────────────
def smooth(a, b, x):
    """smoothstep：a→0，b→1"""
    u = np.clip((x - a) / (b - a + 1e-9), 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def ease_io(u):
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def _box1d(a, r, axis):
    if r < 1:
        return a
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    p = np.pad(a, pad, mode="constant")
    cs = np.cumsum(p, axis=axis, dtype=np.float64)
    n = a.shape[axis]
    hi = np.take(cs, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(cs, np.arange(0, n), axis=axis)
    return ((hi - lo) / (2 * r + 1)).astype(np.float32)


def blur(a, r, passes=3):
    """三次盒式模糊 ≈ 高斯模糊（纯 numpy，任意 dtype=float32）"""
    for _ in range(passes):
        a = _box1d(a, r, 0)
        a = _box1d(a, r, 1)
    return a


def upsample(a, W, H):
    """(h,w,3) float32 → (H,W,3) float32，双线性"""
    out = np.empty((H, W, 3), np.float32)
    for c in range(3):
        im = Image.fromarray(np.ascontiguousarray(a[..., c], dtype=np.float32))
        out[..., c] = np.asarray(im.resize((W, H), Image.BILINEAR), np.float32)
    return out


# ───────────────────────── 3. 字体与文字 ─────────────────────────
CJK_FONTS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
LATIN_FONTS = [
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
_BOLD_WORDS = ("black", "heavy", "bold", "semibold", "medium")


def _load_font(path, size):
    """打开字体；.ttc 会遍历子字体，优先挑粗体/压缩体"""
    idxs = range(0, 10) if path.lower().endswith((".ttc", ".otc")) else [0]
    best = None
    for i in idxs:
        try:
            f = ImageFont.truetype(path, size, index=i)
        except Exception:
            break
        name = " ".join(f.getname()).lower()
        score = 2 if any(w in name for w in _BOLD_WORDS) else 0
        if "condensed" in name:
            score += 1
        if best is None or score > best[0]:
            best = (score, f)
        if score >= 3:
            break
    return best[1] if best else None


def _can_render(font, text):
    """能画出字形（不同字符的位图不同，且非空）"""
    masks = []
    for ch in dict.fromkeys(text):
        if ch.isspace():
            continue
        im = Image.new("L", (int(font.size * 1.6), int(font.size * 1.8)), 0)
        ImageDraw.Draw(im).text((4, 4), ch, font=font, fill=255)
        a = np.asarray(im)
        if a.max() == 0:
            return False
        masks.append(a.tobytes())
    return len(set(masks)) >= min(2, len(masks))


def pick_font(kind, size, text):
    for path in (CJK_FONTS if kind == "cjk" else LATIN_FONTS):
        if not os.path.exists(path):
            continue
        f = _load_font(path, size)
        if f is not None and _can_render(f, text):
            return f
    return None


def make_text(text, size, kind, W, H, cy=0.5, glow=6.0):
    """把文字画成蒙版，返回裁剪后的方框 + 清晰/柔光两层 + 采样点"""
    font = pick_font(kind, size, text)
    if font is None:
        print("[warn] 找不到可渲染「%s」的%s字体，已跳过该文字" % (text, "中文" if kind == "cjk" else "拉丁"))
        return None
    img = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(img)
    bb = d.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((W - tw) / 2 - bb[0], H * cy - th / 2 - bb[1]), text, font=font, fill=255)
    a = np.asarray(img, np.float32) / 255.0
    ys, xs = np.nonzero(a > 0.5)
    if len(xs) == 0:
        return None
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    sharp = a[y0:y1, x0:x1].copy()
    soft = np.asarray(img.crop((x0, y0, x1, y1)).filter(ImageFilter.GaussianBlur(glow)), np.float32) / 255.0
    return {"box": (x0, y0, x1, y1), "sharp": sharp, "soft": soft,
            "pts": np.stack([xs, ys], 1).astype(np.float32)}


def add_text(buf, layer, alpha, color):
    if layer is None or alpha <= 0.002:
        return
    x0, y0, x1, y1 = layer["box"]
    a = (0.50 * layer["sharp"] + 0.55 * layer["soft"]) * float(alpha)
    buf[y0:y1, x0:x1] += a[..., None] * np.asarray(color, np.float32)


def add_shine(buf, layer, t, t0, dur, amp=0.9):
    """文字上的一道扫光（从左到右），让金属字更有质感"""
    if layer is None:
        return
    u = (t - t0) / dur
    if u <= 0.0 or u >= 1.0:
        return
    x0, y0, x1, y1 = layer["box"]
    w = float(x1 - x0)
    xs = np.arange(x0, x1, dtype=np.float32)
    band = np.exp(-0.5 * ((xs - (x0 - 0.15 * w + u * 1.3 * w)) / (0.07 * w)) ** 2)
    a = layer["sharp"] * band[None, :] * float(amp * math.sin(math.pi * u) ** 0.6)
    buf[y0:y1, x0:x1] += a[..., None] * np.array([1.0, 0.97, 0.86], np.float32)


# ───────────────────────── 4. 场景构建（确定性） ─────────────────────────
def _build_streams(rng, W, H, S, per_ribbon, ns=7):
    NS = ns
    n = per_ribbon * NS
    sid = np.repeat(np.arange(NS), per_ribbon)
    kind = rng.choice(3, n, p=[0.62, 0.18, 0.20])
    rcol = np.array([PAL["gold"], PAL["gold"], PAL["cyan"], PAL["gold"],
                     PAL["rose"], PAL["gold"], PAL["cyan"]], np.float32)[:NS]
    far = np.array([0, 1, 0, 0, 1, 0, 0][:NS], bool)      # 远景带：更宽、更暗，制造纵深
    return {
        "W": W, "H": H, "S": S, "n": n, "sid": sid, "ns": NS, "far": far,
        "slant": rng.uniform(-0.24, 0.24, NS),
        "xs": np.linspace(0.07, 0.93, NS) * W + rng.uniform(-0.03, 0.03, NS) * W,
        "A1": rng.uniform(60, 115, NS) * S, "L1": rng.uniform(700, 1150, NS) * S,
        "P1": rng.uniform(0, 6.283, NS),
        "A2": rng.uniform(22, 46, NS) * S, "L2": rng.uniform(280, 430, NS) * S,
        "P2": rng.uniform(0, 6.283, NS),
        "width": np.where(far, rng.uniform(20, 30, NS), rng.uniform(4.5, 11, NS)) * S,
        "L3": rng.uniform(380, 620, NS) * S,          # 亮纹波长（流光向下流动）
        "P3": rng.uniform(0, 6.283, NS),
        "rcol": rcol,
        "y0": rng.uniform(-0.2 * H, 1.2 * H, n),
        "v": rng.uniform(230, 430, n) * S,
        "off": rng.normal(0, 1, n),
        "ph": rng.uniform(0, 6.283, n),
        "br": (rng.uniform(0.25, 1.0, n) ** 1.6).astype(np.float32),
        "col": np.array([PAL["gold"], PAL["cyan"], PAL["rose"]], np.float32)[kind],
    }


def stream_xy(st, t):
    """流光带在 t 时刻的粒子坐标（解析式，循环下落）"""
    H, S = st["H"], st["S"]
    sid = st["sid"]
    y = np.mod(st["y0"] + st["v"] * t, 1.4 * H) - 0.2 * H
    cx = (st["xs"][sid] + st["slant"][sid] * (y - 0.5 * H)
          + st["A1"][sid] * np.sin(2 * np.pi * y / st["L1"][sid] + st["P1"][sid] + 0.35 * t)
          + st["A2"][sid] * np.sin(2 * np.pi * y / st["L2"][sid] + st["P2"][sid] - 0.22 * t))
    x = cx + st["off"] * st["width"][sid] + 5 * S * np.sin(st["ph"] + 2.1 * t)
    return x, y


def add_ribbons(buf, sc, t, k):
    """把每条流光带画成连续柔光带（解析式：沿 y 向下流动的亮纹），叠加在粒子之上"""
    st = sc["stream"]
    W, H, yy = st["W"], st["H"], sc["yy"]
    env = 0.38 + 0.62 * (1.0 - yy / H) ** 0.8                          # 上亮下暗：光在下落中消散
    env = env * (1.0 - 0.45 * np.exp(-((yy - 0.5 * H) / (0.20 * H)) ** 2))   # 文字带附近压暗
    for s in range(st["ns"]):
        cx = (st["xs"][s] + st["slant"][s] * (yy - 0.5 * H)
              + st["A1"][s] * np.sin(2 * np.pi * yy / st["L1"][s] + st["P1"][s] + 0.35 * t)
              + st["A2"][s] * np.sin(2 * np.pi * yy / st["L2"][s] + st["P2"][s] - 0.22 * t))
        p1 = (0.5 + 0.5 * np.sin(2 * np.pi * yy / st["L3"][s] - 2.6 * t + st["P3"][s])) ** 4
        p2 = (0.5 + 0.5 * np.sin(2 * np.pi * yy / (st["L3"][s] * 0.37) - 4.1 * t + 1.7 * st["P3"][s])) ** 2
        flow = 0.12 + 0.88 * p1 * (0.55 + 0.45 * p2)
        amp = (0.14 if st["far"][s] else 0.42) * k
        sig = st["width"][s]
        x0 = int(max(0, math.floor(float(cx.min()) - 3 * sig)))
        x1 = int(min(W, math.ceil(float(cx.max()) + 3 * sig)))
        if x1 <= x0:
            continue
        d = (np.arange(x0, x1, dtype=np.float32)[None, :] - cx[:, None]) / sig
        prof = np.exp(-0.5 * d * d) * (flow * env)[:, None]
        buf[:, x0:x1] += prof[..., None] * np.float32(amp) * st["rcol"][s]


def build_scene(cfg: Cfg) -> dict:
    W, H = cfg.W, cfg.H
    S = H / 1080.0
    rng = np.random.default_rng(cfg.SEED)
    sc = {"cfg": cfg, "W": W, "H": H, "S": S}
    sc["yy"] = np.arange(H, dtype=np.float32)

    # 背景：深空蓝渐变 + 中心微光 + 暗角
    yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    xx = np.linspace(0, 1, W, dtype=np.float32)[None, :]
    top = np.array([0.010, 0.016, 0.040], np.float32)
    bot = np.array([0.026, 0.036, 0.086], np.float32)
    bg = top[None, None, :] + (bot - top)[None, None, :] * yy[..., None]
    r2 = (xx - 0.5) ** 2 + ((yy - 0.5) * (H / W)) ** 2
    bg = bg + (0.030 * np.exp(-r2 / 0.06))[..., None] * np.array([0.55, 0.65, 1.0], np.float32)
    hz = np.exp(-((1.0 - yy) / 0.16) ** 2)                      # 地平线暖光（底部金色晨曦）
    bg = bg + (0.075 * hz)[..., None] * np.array([1.0, 0.62, 0.30], np.float32)
    sc["bg"] = np.ascontiguousarray(bg, np.float32)
    sc["vig"] = (1.0 - 0.50 * np.clip(r2 / 0.42, 0, 1) ** 1.3).astype(np.float32)
    sc["radial"] = (0.45 + 0.55 * np.exp(-r2 / 0.10)).astype(np.float32)

    # 静态星点
    n = 1100
    sc["star"] = {
        "x": rng.uniform(0, W, n), "y": rng.uniform(0, H, n),
        "b": (rng.uniform(0.08, 0.55, n) ** 1.5).astype(np.float32),
        "ph": rng.uniform(0, 6.283, n), "f": rng.uniform(1.2, 4.0, n),
        "col": np.tile(np.array([0.80, 0.88, 1.00], np.float32), (n, 1)),
    }

    # 流光带（主层）
    sc["stream"] = _build_streams(rng, W, H, S, per_ribbon=2600, ns=5)

    # 飘落星屑
    n = 2600
    sc["dust"] = {
        "x0": rng.uniform(0, W, n), "y0": rng.uniform(0, H, n),
        "v": rng.uniform(35, 120, n) * S, "amp": rng.uniform(10, 34, n) * S,
        "f": rng.uniform(0.3, 0.9, n), "ph": rng.uniform(0, 6.283, n),
        "b": rng.uniform(0.2, 0.9, n).astype(np.float32),
        "col": np.array([PAL["pale"], PAL["gold"], PAL["rose"], PAL["cyan"]], np.float32)[rng.choice(4, n)],
    }

    # 文字层与粒子汇聚阶段
    P = 36000
    sc["pool_stream"] = _build_streams(rng, W, H, S, per_ribbon=-(-P // 7), ns=7)
    P = sc["pool_stream"]["n"]          # 与流光粒子数严格一致
    sc["pool"] = {
        "n": P, "ph": rng.uniform(0, 6.283, P),
        "ang": rng.uniform(0, 6.283, P),
        "tw": rng.uniform(0.55, 1.0, P).astype(np.float32),
        "col0": sc["pool_stream"]["col"],
    }
    specs = [
        (cfg.OLD_YEAR, "latin", int(300 * S), PAL["silver"], T_OLD, 1.7, 0.50),
        ("3", "latin", int(640 * S), PAL["pale"], T_COUNT[0], 0.50, 0.50),
        ("2", "latin", int(640 * S), PAL["pale"], T_COUNT[1], 0.45, 0.50),
        ("1", "latin", int(640 * S), PAL["pale"], T_COUNT[2], 0.45, 0.50),
        (cfg.YEAR, "latin", int(470 * S), PAL["gold"], T_NEW, 0.95, 0.50),
        (cfg.CN, "cjk", int(250 * S), PAL["gold"], T_CN, 1.20, 0.46),
    ]
    phases = []
    for text, kind, size, col, t0, dur, cy in specs:
        layer = make_text(text, size, kind, W, H, cy=cy, glow=7.0 * S)
        if layer is None:
            continue
        pick = rng.integers(0, len(layer["pts"]), P)
        pts = layer["pts"][pick] + rng.uniform(-0.5, 0.5, (P, 2)).astype(np.float32)
        phases.append({"t0": t0, "dur": dur, "px": pts[:, 0], "py": pts[:, 1],
                       "col": np.tile(np.asarray(col, np.float32), (P, 1)), "layer": layer})
    sc["phases"] = phases
    sc["en_layer"] = make_text("%s %s" % (cfg.EN, cfg.YEAR), int(54 * S), "latin", W, H, cy=0.665, glow=3.0 * S)
    sc["bless_layer"] = make_text(cfg.BLESS, int(44 * S), "cjk", W, H, cy=0.795, glow=3.0 * S) if cfg.BLESS else None
    sc["brand_layer"] = make_text(cfg.BRAND, int(30 * S), "cjk", W, H, cy=0.90, glow=2.0 * S) if cfg.BRAND else None

    # 烟花
    shells = []
    for i, tb in enumerate(SHELL_TIMES):
        big = (i == 0)
        ns = int(rng.uniform(700, 1100) * (1.45 if big else 1.0))
        v0 = rng.uniform(700, 950, ns) * S * (1.12 if big else 1.0)
        v0 = v0 * (0.30 + 0.70 * rng.uniform(0.0, 1.0, ns) ** 0.5)   # 速度有层次：外圈亮、内层填满
        ang = rng.uniform(0, 6.283, ns)
        base = np.asarray(PAL[SHELL_COLORS[i % len(SHELL_COLORS)]], np.float32)
        shells.append({
            "tb": tb, "t0": tb - 1.05, "n": ns,
            "x": W * (0.5 if big else rng.uniform(0.08, 0.92)),
            "y": H * (0.21 if big else rng.uniform(0.10, 0.29)),
            "lx": W * (0.5 if big else rng.uniform(0.10, 0.90)) + rng.uniform(-80, 80) * S,
            "vx": np.cos(ang) * v0, "vy": np.sin(ang) * v0,
            "life": rng.uniform(1.5, 2.3, ns), "ph": rng.uniform(0, 6.283, ns),
            "col": np.tile(base, (ns, 1)) * rng.uniform(0.75, 1.0, (ns, 1)).astype(np.float32),
            "k": 2.4, "g": 250.0 * S,
            "cdx": rng.normal(0, 6 * S, 80), "cdy": rng.normal(0, 6 * S, 80),
        })
    sc["shells"] = shells

    # 冲击波环
    rings = []
    for t0, amp, name in ((5.25, 0.7, "pale"), (6.45, 0.7, "pale"), (7.45, 0.7, "pale"),
                          (T_NEW, 1.0, "white"), (T_NEW + 0.12, 0.9, "gold")):
        n = 280
        rings.append({"t0": t0, "amp": amp, "ang": rng.uniform(0, 6.283, n),
                      "jr": rng.uniform(0.97, 1.03, n),
                      "col": np.tile(np.asarray(PAL[name], np.float32), (n, 1))})
    sc["rings"] = rings
    sc["flashes"] = ((5.25, 0.10), (6.45, 0.10), (7.45, 0.12), (T_NEW, 0.36))
    return sc


# ───────────────────────── 5. 单帧渲染 ─────────────────────────
def _pool_state(sc, t):
    """文字粒子池：逐段从流光位置混合到各个文字版式（无状态链式插值）"""
    pl, st = sc["pool"], sc["pool_stream"]
    x, y = stream_xy(st, t)
    col = pl["col0"]
    w = 0.30
    for ph in sc["phases"]:
        u = (t - ph["t0"]) / ph["dur"]
        if u <= 0:
            break
        e = ease_io(u)
        swirl = (1.0 - e) * 46.0 * sc["S"]
        a = pl["ang"] + 3.0 * u
        x = x + (ph["px"] - x) * e + swirl * np.cos(a)
        y = y + (ph["py"] - y) * e + swirl * np.sin(a)
        col = col + (ph["col"] - col) * e
        w = w + (0.55 - w) * e
    jit = 1.3 * sc["S"]
    x = x + jit * np.sin(pl["ph"] + 5.0 * t)
    y = y + jit * np.cos(pl["ph"] * 1.7 + 4.3 * t)
    return x, y, col, w


def render_frame(sc: dict, fi: int) -> np.ndarray:
    cfg = sc["cfg"]
    W, H, S = sc["W"], sc["H"], sc["S"]
    t = fi / cfg.FPS
    X, Y, Wt, C = [], [], [], []

    def add(x, y, w, col):
        x = np.atleast_1d(np.asarray(x, np.float32))
        y = np.atleast_1d(np.asarray(y, np.float32))
        w = np.broadcast_to(np.asarray(w, np.float32), x.shape).astype(np.float32)
        col = np.asarray(col, np.float32)
        if col.ndim == 1:
            col = np.tile(col, (x.size, 1))
        X.append(x)
        Y.append(y)
        Wt.append(w)
        C.append(col)

    def trail(fn, K, dt, decay, w, col):
        """沿时间回溯 K 步画拖尾，权重指数衰减"""
        for j in range(K):
            x, y = fn(t - j * dt)
            add(x, y, w * math.exp(-decay * j), col)

    # 星点
    st = sc["star"]
    add(st["x"], st["y"], st["b"] * (0.6 + 0.4 * np.sin(st["ph"] + st["f"] * t)), st["col"])

    # 流光带（贯穿全片）
    s = sc["stream"]
    k = float(smooth(0.0, 1.4, t) * (1.0 - 0.35 * smooth(19.5, 24.0, t)))
    trail(lambda tt: stream_xy(s, tt), 8, 0.011, 0.45, s["br"] * (0.85 * k), s["col"])

    # 星屑
    d = sc["dust"]
    kd = float(0.25 + 0.75 * smooth(7.8, 9.0, t))
    yd = np.mod(d["y0"] + d["v"] * t, H)
    xd = d["x0"] + d["amp"] * np.sin(d["ph"] + d["f"] * t * 2.0)
    add(xd, yd, d["b"] * (0.5 + 0.5 * np.sin(d["ph"] + 3.1 * t)) * (0.45 * kd), d["col"])

    # 文字粒子池
    px, py, pcol, pw = _pool_state(sc, t)
    tw = 0.72 + 0.28 * np.sin(sc["pool"]["ph"] + 7.3 * t)
    for j, (dj, wj) in enumerate(((0.0, 0.5), (0.02, 0.3), (0.04, 0.2))):
        if j == 0:
            add(px, py, pw * tw * wj, pcol)
        else:
            add(*_pool_state(sc, t - dj)[:2], pw * tw * wj, pcol)

    # 烟花
    for sh in sc["shells"]:
        if t < sh["t0"] or t > sh["tb"] + 2.4:
            continue
        if t < sh["tb"]:                                   # 升空弹道
            u = (t - sh["t0"]) / (sh["tb"] - sh["t0"])
            yl = H * 1.03
            for j in range(6):
                uj = u - j * 0.018
                if uj <= 0:
                    continue
                e = 1.0 - (1.0 - uj) ** 2
                add(sh["lx"] + (sh["x"] - sh["lx"]) * uj, yl + (sh["y"] - yl) * e,
                    0.55 * math.exp(-0.4 * j), np.asarray(PAL["pale"], np.float32))
            continue
        tau = t - sh["tb"]
        kk, g = sh["k"], sh["g"]
        # 爆心闪光
        if tau < 0.30:
            n = 80
            a = np.asarray(PAL["white"], np.float32)
            add(sh["x"] + sh["cdx"], sh["y"] + sh["cdy"],
                np.full(n, 0.70 * (1 - tau / 0.30) ** 2, np.float32), np.tile(a, (n, 1)))
        live = tau < sh["life"]
        if not live.any():
            continue
        for j in range(8):
            tj = np.maximum(tau - j * 0.012, 0.0)
            e = np.exp(-kk * tj)
            x = sh["x"] + sh["vx"] * (1 - e) / kk
            y = sh["y"] + sh["vy"] * (1 - e) / kk + (g / kk) * (tj - (1 - e) / kk)
            b = np.clip(1 - tj / sh["life"], 0.0, 1.0) ** 1.5 * (0.55 + 0.45 * np.sin(sh["ph"] + 26 * tj) ** 2)
            w = np.where(live, 3.0 * b * math.exp(-0.35 * j), 0.0)
            add(x, y, w, sh["col"])

    # 冲击波环
    for rg in sc["rings"]:
        tau = t - rg["t0"]
        if tau < 0 or tau > 0.85:
            continue
        r = (30 * S + 1500 * S * (1 - math.exp(-2.4 * tau)) / 2.4) * rg["jr"]
        add(W / 2 + np.cos(rg["ang"]) * r, H / 2 + np.sin(rg["ang"]) * r,
            np.full(len(r), 0.55 * rg["amp"] * (1 - tau / 0.85) ** 2, np.float32), rg["col"])

    # ── 累加成 HDR 缓冲（双线性溅射）──
    x = np.concatenate(X)
    y = np.concatenate(Y)
    w = np.concatenate(Wt)
    c = np.concatenate(C)
    m = (x >= 0) & (x < W - 1) & (y >= 0) & (y < H - 1) & (w > 1e-4)
    x, y, w, c = x[m], y[m], w[m], c[m]
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    idx = y0 * W + x0
    ii = np.concatenate([idx, idx + 1, idx + W, idx + W + 1])
    ww = np.concatenate([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]) * np.tile(w, 4)
    cc = np.tile(c, (4, 1))
    acc = np.zeros((3, H * W), np.float64)
    for ch in range(3):
        acc[ch] = np.bincount(ii, weights=ww * cc[:, ch], minlength=H * W)
    buf = acc.reshape(3, H, W).transpose(1, 2, 0).astype(np.float32)

    # 背景 + 文字柔光层 + 闪光
    buf += sc["bg"]
    add_ribbons(buf, sc, t, k)
    phs = sc["phases"]
    if not phs:
        print("[warn] 没有可用字体，文字层已全部跳过（只剩流光与烟花）")
    for i, ph in enumerate(phs):
        u = (t - ph["t0"]) / ph["dur"]
        a = float(smooth(0.35, 0.85, u))          # 文字提前亮相，段与段之间不留空档
        if i + 1 < len(phs):
            a *= 1.0 - float(smooth(0.0, 0.28, t - phs[i + 1]["t0"]))
        add_text(buf, ph["layer"], a, ph["col"][0])
    if len(phs) > 4:
        add_shine(buf, phs[4]["layer"], t, T_NEW + 1.35, 1.25, 0.95)   # 「2027」扫光
    if phs:
        add_shine(buf, phs[-1]["layer"], t, T_CN + 1.55, 1.30, 0.85)   # 「新年快乐」扫光
        add_shine(buf, phs[-1]["layer"], t, T_CN + 5.20, 1.30, 0.70)
    add_text(buf, sc["en_layer"], float(smooth(T_EN, T_EN + 1.2, t)), PAL["pale"])
    add_text(buf, sc["bless_layer"], float(smooth(T_BLESS, T_BLESS + 1.4, t)), PAL["silver"])
    add_text(buf, sc["brand_layer"], float(smooth(T_BLESS + 0.8, T_BLESS + 2.2, t)), PAL["pale"])
    for tf, amp in sc["flashes"]:
        if t >= tf:
            buf += (amp * math.exp(-(t - tf) / 0.22)) * sc["radial"][..., None] * np.array([1.0, 0.93, 0.78], np.float32)

    # 辉光（两级 bloom）
    b = np.maximum(buf - 0.45, 0.0)
    h4, w4 = H // 4, W // 4
    s4 = b.reshape(h4, 4, w4, 4, 3).mean(axis=(1, 3))
    s8 = s4.reshape(h4 // 2, 2, w4 // 2, 2, 3).mean(axis=(1, 3))
    s4 = blur(s4, 2)
    s8 = blur(s8, 3)
    s8 = upsample(s8, w4, h4)
    buf += upsample(0.55 * s4 + 0.95 * s8, W, H)

    # 色调映射 + 暗角 + 首尾淡入淡出
    out = 1.0 - np.exp(-1.4 * buf)
    out *= sc["vig"][..., None]
    out *= float(smooth(0.0, 0.55, t) * (1.0 - smooth(T_OUT, T_TOTAL - 0.05, t)))
    return (np.clip(out, 0, 1) * 255.0 + 0.5).astype(np.uint8)


# ───────────────────────── 6. 原创配乐（纯 numpy 合成） ─────────────────────────
def _fftconv(a, b):
    n = len(a) + len(b) - 1
    m = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(a, m) * np.fft.rfft(b, m), m)[:n]


def synth_audio(path, dur=T_TOTAL, sr=44100, seed=2027, shell_times=()):
    rng = np.random.default_rng(seed + 7)
    n = int(dur * sr)
    L = np.zeros(n)
    R = np.zeros(n)

    def put(sig, t0, gain=1.0, pan=0.0):
        i0 = int(t0 * sr)
        if i0 >= n or i0 < 0:
            return
        sig = sig[: n - i0]
        L[i0:i0 + len(sig)] += sig * gain * math.cos((pan + 1) * math.pi / 4)
        R[i0:i0 + len(sig)] += sig * gain * math.sin((pan + 1) * math.pi / 4)

    def tone(freq, length, decay, harm=((1, 1.0),), attack=0.004):
        m = int(length * sr)
        tt = np.arange(m) / sr
        s = sum(a * np.sin(2 * np.pi * freq * h * tt) for h, a in harm)
        return s * np.exp(-tt / decay) * np.minimum(1.0, tt / attack)

    def noise(length, decay, smooth_k=0):
        m = int(length * sr)
        x = rng.standard_normal(m)
        if smooth_k > 1:                                   # 简单低通
            ker = np.hanning(smooth_k)
            x = np.convolve(x, ker / ker.sum(), mode="same")
        return x * np.exp(-np.arange(m) / sr / decay)

    def pad(freqs, t0, length, gain):
        m = int(length * sr)
        tt = np.arange(m) / sr
        s = np.zeros(m)
        for f in freqs:
            for det in (-0.35, 0.35):
                ff = f * (1 + det / 100.0)
                p0 = rng.uniform(0, 6.283)
                s += np.sin(2 * np.pi * ff * tt + p0) + 0.25 * np.sin(4 * np.pi * ff * tt + p0) \
                    + 0.12 * np.sin(6 * np.pi * ff * tt + p0)
        env = np.clip(np.minimum(tt / 1.4, (length - tt) / 1.6), 0, 1)
        put(s * env, t0, gain / len(freqs))

    # 铺底和弦：D add9 → D → G → D
    pad([146.83, 220.00, 293.66, 329.63, 369.99], 0.0, 8.2, 0.50)
    pad([146.83, 220.00, 293.66, 369.99, 440.00, 587.33], 8.0, 8.5, 0.70)
    pad([196.00, 246.94, 293.66, 392.00, 493.88], 16.0, 4.5, 0.65)
    pad([146.83, 220.00, 293.66, 369.99, 440.00], 20.0, 4.0, 0.60)

    # 倒计时滴答（音高递增）
    for (tt, f) in ((5.25, 660.0), (6.45, 740.0), (7.45, 880.0)):
        put(tone(f, 0.30, 0.05, harm=((1, 1.0), (2, 0.4))), tt, 0.34)
        put(noise(0.03, 0.008), tt, 0.18)

    # 蓄力上扬（6.8→8.0）
    m = int(1.2 * sr)
    ris = np.convolve(rng.standard_normal(m), np.hanning(24) / 12.0, mode="same")
    put(ris * (np.arange(m) / m) ** 2.5, 6.8, 0.22)

    # 新年重击
    m = int(1.6 * sr)
    tt = np.arange(m) / sr
    fsw = 38 + (110 - 38) * np.exp(-tt / 0.18)
    put(np.sin(2 * np.pi * np.cumsum(fsw) / sr) * np.exp(-tt / 0.45), T_NEW, 0.95)
    put(noise(0.9, 0.18), T_NEW, 0.32)
    put(noise(1.6, 0.55, smooth_k=9), T_NEW, 0.16)

    # 铃音琶音
    notes = [587.33, 659.25, 739.99, 880.00, 987.77, 1174.66]
    for i, tb in enumerate(np.arange(8.0, 22.0, 0.25)):
        f = notes[int(rng.integers(0, len(notes)))]
        put(tone(f, 1.2, 0.35, harm=((1, 1.0), (2.76, 0.35), (5.4, 0.12))),
            float(tb), 0.085, pan=0.45 if i % 2 else -0.45)

    # 烟花声
    for i, tb in enumerate(shell_times):
        pan = ((i * 37) % 100) / 50.0 - 1.0
        put(noise(0.12, 0.03), tb, 0.20, pan)
        put(tone(95.0, 0.30, 0.07), tb, 0.30, pan)
        for _ in range(22):
            put(noise(0.012, 0.003), tb + float(rng.uniform(0.05, 0.70)), 0.07, pan)

    # 混响（指数衰减噪声脉冲响应）
    m = int(1.8 * sr)
    ir_env = np.exp(-np.arange(m) / sr / 0.45)
    for ch in (0, 1):
        dry = L if ch == 0 else R
        ir = rng.standard_normal(m) * ir_env
        wet = _fftconv(dry, ir)[:n]
        wet *= 0.22 / (np.abs(wet).max() + 1e-9) * np.abs(dry).max()
        dry += wet

    mix = np.stack([L, R], 1)
    mix *= 0.89 / (np.abs(mix).max() + 1e-9)
    tt = np.arange(n) / sr
    env = np.clip(tt / 0.4, 0, 1) * np.clip((dur - tt) / 1.6, 0, 1)
    mix = np.tanh(mix * env[:, None] * 1.05) / 1.05
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes())
    return path


# ───────────────────────── 7. 编码器（自动回退） ─────────────────────────
def _rate_to_bps(v):
    """把 '14M' / '5000k' / '14000000' 这类码率写法换算成 bit/s。"""
    s = str(v).strip().lower()
    mul = 1
    for suf, m in (("k", 1000), ("m", 1000000), ("g", 1000000000)):
        if s.endswith(suf):
            mul, s = m, s[:-1]
            break
    return int(float(s) * mul)


class FFmpegWriter:
    kind = "ffmpeg (H.264 + AAC)"

    def __init__(self, path, W, H, fps, audio, ffmpeg, maxrate=None):
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H), "-r", str(fps), "-i", "-"]
        if audio:
            cmd += ["-i", audio]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "22"]
        if maxrate:
            # VBV + 帧线程：码率分配依赖线程时序，输出无法逐字节复现，故改为可选
            bps = _rate_to_bps(maxrate)
            cmd += ["-maxrate", str(bps), "-bufsize", str(2 * bps)]
        cmd += ["-pix_fmt", "yuv420p"]
        if audio:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"]
        cmd += ["-movflags", "+faststart", path]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, data):
        self.p.stdin.write(data)

    def close(self):
        self.p.stdin.close()
        if self.p.wait() != 0:
            raise RuntimeError("ffmpeg 编码失败")


class Cv2Writer:
    kind = "OpenCV (mp4v，无音轨)"

    def __init__(self, path, W, H, fps, audio, ffmpeg=None):
        import cv2
        self.cv2, self.W, self.H = cv2, W, H
        self.vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))

    def write(self, data):
        a = np.frombuffer(data, np.uint8).reshape(self.H, self.W, 3)
        self.vw.write(np.ascontiguousarray(a[:, :, ::-1]))

    def close(self):
        self.vw.release()


class GifWriter:
    kind = "GIF (Pillow，无音轨)"

    def __init__(self, path, W, H, fps, audio, ffmpeg=None):
        self.path, self.W, self.H, self.fps = path, W, H, fps
        self.step = max(1, int(round(W / 640)))
        self.frames = []

    def write(self, data):
        a = np.frombuffer(data, np.uint8).reshape(self.H, self.W, 3)
        im = Image.fromarray(a).resize((self.W // self.step, self.H // self.step), Image.LANCZOS)
        self.frames.append(im.convert("P", palette=Image.ADAPTIVE, colors=128))

    def close(self):
        self.frames[0].save(self.path, save_all=True, append_images=self.frames[1:],
                            duration=int(1000 / self.fps), loop=0, optimize=True)


def find_ffmpeg(explicit=None, auto=True):
    for cand in (explicit, os.environ.get("FFMPEG"), shutil.which("ffmpeg")):
        if cand and os.path.exists(cand):
            return cand
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    if auto:
        print("[deps] 未找到 ffmpeg，尝试安装 imageio-ffmpeg ...")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "imageio-ffmpeg"])
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return None


def make_writer(path, W, H, fps, audio, ffmpeg, auto=True, maxrate=None):
    if ffmpeg:
        return FFmpegWriter(path, W, H, fps, audio, ffmpeg, maxrate=maxrate)
    try:
        import cv2  # noqa: F401
        return Cv2Writer(path, W, H, fps, audio)
    except Exception:
        pass
    if not path.lower().endswith(".gif"):
        path = os.path.splitext(path)[0] + ".gif"
    return GifWriter(path, W, H, fps, audio)


# ───────────────────────── 8. 主流程 ─────────────────────────
_SC = None


def _init_worker(cfg_dict):
    global _SC
    _SC = build_scene(Cfg(**cfg_dict))


def _render_bytes(fi):
    return render_frame(_SC, fi).tobytes()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="流光跨年 2027 —— Python 跨年短片生成器")
    ap.add_argument("--out", default=None, help="输出文件（默认 流光跨年<年份>.mp4）")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--seed", type=int, default=2027)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1), help="并行渲染进程数")
    ap.add_argument("--year", default="2027")
    ap.add_argument("--old-year", default="2026")
    ap.add_argument("--cn", default="新年快乐")
    ap.add_argument("--en", default="HAPPY NEW YEAR")
    ap.add_argument("--bless", default="愿每一束流光，都落在你心之所向")
    ap.add_argument("--brand", default="", help="结尾小字署名，可留空")
    ap.add_argument("--ffmpeg", default=None, help="指定 ffmpeg 可执行文件路径")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--maxrate", default=None,
                    help="给 H.264 加码率上限（如 14M）。开启后 x264 的 VBV + 帧线程不可逐字节复现；"
                         "默认不限码率，以保证同种子输出完全一致")
    ap.add_argument("--still", default=None, help="只导出这些时间点（秒，逗号分隔）的 PNG")
    ap.add_argument("--still-dir", default="preview")
    ap.add_argument("--frames", default=None, help="只渲染帧区间，如 0:240")
    ap.add_argument("--no-auto-install", action="store_true")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    W = max(64, a.width - a.width % 8)
    H = max(64, a.height - a.height % 8)
    if (W, H) != (a.width, a.height):
        print("[info] 尺寸已对齐到 8 的倍数：%dx%d" % (W, H))
    cfg = Cfg(W=W, H=H, FPS=a.fps, SEED=a.seed, YEAR=a.year, OLD_YEAR=a.old_year,
              CN=a.cn, EN=a.en, BLESS=a.bless, BRAND=a.brand)
    auto = not a.no_auto_install

    if a.still:
        sc = build_scene(cfg)
        os.makedirs(a.still_dir, exist_ok=True)
        for s in a.still.split(","):
            t = float(s)
            fi = min(int(round(t * cfg.FPS)), int(T_TOTAL * cfg.FPS) - 1)
            p = os.path.join(a.still_dir, "frame_%05.2fs.png" % t)
            Image.fromarray(render_frame(sc, fi)).save(p)
            print("[still]", p)
        return 0

    out = a.out or "流光跨年%s.mp4" % cfg.YEAR
    total = int(T_TOTAL * cfg.FPS)
    f0, f1 = 0, total
    if a.frames:
        f0, f1 = (int(v) for v in a.frames.split(":"))
        f1 = min(f1, total)
    audio = None
    if not a.no_audio:
        audio = os.path.splitext(out)[0] + ".wav"
        synth_audio(audio, shell_times=SHELL_TIMES)
        print("[audio]", audio)
    ffmpeg = find_ffmpeg(a.ffmpeg, auto=auto)
    wr = make_writer(out, W, H, cfg.FPS, audio, ffmpeg, auto=auto, maxrate=a.maxrate)
    out = getattr(wr, "path", out)
    print("[video] %s  %dx%d@%dfps  %d 帧  编码器：%s" % (out, W, H, cfg.FPS, f1 - f0, wr.kind))

    t0 = time.time()
    if a.jobs > 1:
        import multiprocessing as mp
        with mp.Pool(a.jobs, initializer=_init_worker, initargs=(asdict(cfg),)) as pool:
            for i, data in enumerate(pool.imap(_render_bytes, range(f0, f1), chunksize=2)):
                wr.write(data)
                if (i + 1) % 60 == 0 or i + 1 == f1 - f0:
                    el = time.time() - t0
                    print("[%5.1f%%] %d/%d 帧  %.1fs  预计剩余 %.0fs"
                          % (100.0 * (i + 1) / (f1 - f0), i + 1, f1 - f0, el,
                             el / (i + 1) * (f1 - f0 - i - 1)), flush=True)
    else:
        _init_worker(asdict(cfg))
        for i, fi in enumerate(range(f0, f1)):
            wr.write(_render_bytes(fi))
            if (i + 1) % 60 == 0 or i + 1 == f1 - f0:
                print("[%5.1f%%] %d/%d 帧" % (100.0 * (i + 1) / (f1 - f0), i + 1, f1 - f0), flush=True)
    wr.close()
    print("[done] %s  用时 %.1fs" % (out, time.time() - t0))
    if audio and not isinstance(wr, FFmpegWriter):
        print("[note] 当前编码器不支持音轨，配乐已单独保存：%s" % audio)
    return 0


if __name__ == "__main__":
    sys.exit(main())
