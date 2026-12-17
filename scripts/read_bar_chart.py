#!/usr/bin/env python3
"""从柱状图截图里量出每根柱的数值。

读柱状图最容易出两类错：把第 N 根柱读成第 N±1 根（串柱），以及把另一张图的值抄过来。
肉眼读还会受抗锯齿影响。给一个可复现的量法，值就变成能写进「L2 读图记录」的数。

用法：
    python read_bar_chart.py 图.png --ticks 0.0357,0.0268,0.0179,0.0089,0.0000
    python read_bar_chart.py 图.png --ticks 0.0357,0.0268,0.0179,0.0089,0.0000 --region 380,120,1900,800

--ticks 是 y 轴刻度，**自上而下**写全（含 0 基线），必须由使用者从图上读出后填入：
脚本不认刻度数字，只负责把像素行换算成值。刻度要等间距；不等间距脚本会报错。
--region 是 x0,y0,x1,y1 像素范围，用来把左侧参数面板和顶部标题栏排除在外。

**柱顶按 50% 亮度边沿做亚像素定位**，并用「第 1 根柱顶恰在最上刻度线」自校准。
原因：柱顶那一行是抗锯齿的混合像素，按整数像素取「第一根全色像素」会**系统性偏低约 1 像素**，
矮柱（不足两个刻度）会因此把读数抬高一个刻度的百分之几——这类偏差正好落在 L2 读数的有效数字上，
足以把 0.0071 读成 0.0077。校准与分辨率都打在输出里，登记时照抄。

输出每根柱的序号、像素范围、柱顶行、亚像素边沿、换算值（默认 2 位有效数字）。
脚本不画图、不改图，只读。
"""
from __future__ import annotations

import argparse
import sys


def sigfig(v: float, n: int = 2) -> str:
    """按 n 位有效数字输出，**平局一律进位（half-up）**。

    不用 Python 内置 round()：它是银行家舍入（half-even），0.825 会变成 0.82，
    与人工读图时写的 0.83 不一致，同一个读数换台机器复算就变了样。
    这里用 Decimal(repr(v)) + ROUND_HALF_UP，0.825 → 0.83、0.821 → 0.82。
    """
    if v == 0:
        return "0"
    import math
    from decimal import ROUND_HALF_UP, Decimal

    d = n - 1 - math.floor(math.log10(abs(v)))
    q = Decimal(1).scaleb(-d)
    r = Decimal(repr(float(v))).quantize(q, rounding=ROUND_HALF_UP)
    return f"{r:.{max(d, 0)}f}"


def detect(image_path: str, region, bar_rgb=None):
    import numpy as np
    from PIL import Image

    im = Image.open(image_path).convert("RGB")
    a = np.asarray(im).astype(int)
    h, w, _ = a.shape
    x0, y0, x1, y1 = region if region else (0, 0, w, h)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)

    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    if bar_rgb:
        br, bg, bb = bar_rgb
        bar = (abs(r - br) < 40) & (abs(g - bg) < 40) & (abs(b - bb) < 40)
    else:
        # 深蓝/深色柱：蓝通道明显高于红通道，且整体偏暗
        bar = (b > 90) & (b < 200) & (r < 90) & (g < 115) & (b - r > 40)
    mask = np.zeros_like(bar)
    mask[y0:y1, x0:x1] = bar[y0:y1, x0:x1]
    bar = mask

    cols = np.where(bar.any(axis=0))[0]
    if len(cols) == 0:
        raise SystemExit("没找到柱子：检查 --region，或用 --bar-rgb 指定柱子颜色")
    groups = []
    start = prev = cols[0]
    for c in cols[1:]:
        if c - prev > 3:
            groups.append((int(start), int(prev)))
            start = c
        prev = c
    groups.append((int(start), int(prev)))

    gray = (abs(r - g) < 8) & (abs(g - b) < 8) & (r > 200) & (r < 245)
    frac = gray[:, x0:x1].mean(axis=1)
    rows = np.where(frac > 0.55)[0]
    rows = rows[(rows > y0) & (rows < y1)]
    if len(rows) < 2:
        raise SystemExit("没找到足够的横向网格线：检查 --region 是否框住了绘图区")
    gl = []
    s = p = rows[0]
    for y in rows[1:]:
        if y - p > 3:
            gl.append((s + p) / 2.0)
            s = y
        p = y
    gl.append((s + p) / 2.0)

    lum = a.mean(axis=2)
    bars = []
    for cx0, cx1 in groups:
        ys = np.where(bar[:, cx0 : cx1 + 1].any(axis=1))[0]
        top = int(ys.min())
        edge = float(top)
        strip = lum[:, cx0 : cx1 + 1].mean(axis=1)
        win0 = max(y0, top - 60)
        body = float(np.median(strip[top + 6 : top + 16]))
        bg = float(np.median(strip[win0 : max(win0 + 1, top - 4)]))
        if abs(bg - body) > 1e-6:
            norm = (bg - strip) / (bg - body)
            idx = np.where(norm[win0 : top + 10] >= 0.5)[0]
            if len(idx):
                i = int(idx[0]) + win0
                if i > win0:
                    c0, c1 = float(norm[i - 1]), float(norm[i])
                    edge = (i - 1) + (0.5 - c0) / (c1 - c0) if c1 != c0 else float(i)
                else:
                    edge = float(i)
        bars.append((cx0, cx1, top, edge))
    return gl, bars


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从柱状图截图量出每根柱的数值")
    ap.add_argument("image")
    ap.add_argument("--ticks", required=True, help="y 轴刻度，自上而下，逗号分隔，含 0 基线")
    ap.add_argument("--region", default=None, help="x0,y0,x1,y1 像素范围，框住绘图区")
    ap.add_argument("--bar-rgb", default=None, help="柱子颜色，如 31,56,120；默认自动识别深蓝")
    ap.add_argument("--sig", type=int, default=2, help="有效数字位数，默认 2")
    ap.add_argument("--no-subpixel", action="store_true", help="只用整数像素（保留旧行为，用于对比）")
    ap.add_argument("--no-calibrate", action="store_true", help="不做首柱自校准")
    args = ap.parse_args(argv)

    ticks = [float(t) for t in args.ticks.split(",") if t.strip()]
    if len(ticks) < 2:
        raise SystemExit("--ticks 至少两个刻度")
    steps = [ticks[i] - ticks[i + 1] for i in range(len(ticks) - 1)]
    if max(steps) - min(steps) > 0.02 * abs(steps[0]):
        raise SystemExit(f"刻度不等间距，脚本无法线性换算：{ticks}")

    region = tuple(int(v) for v in args.region.split(",")) if args.region else None
    bar_rgb = tuple(int(v) for v in args.bar_rgb.split(",")) if args.bar_rgb else None
    gl, bars = detect(args.image, region, bar_rgb)

    if len(gl) < 2:
        raise SystemExit("检测到的网格线少于 2 条，无法换算；请检查 --region 是否框住绘图区。")
    step_px = gl[1] - gl[0]
    # 有些绘图库会把 0 基线也画成灰线。若检测到的灰线数等于刻度数，
    # 最后一条线就是 0；只有少一条刻度线时才需要向下外推一个刻度。
    if len(gl) == len(ticks):
        base = gl[-1]
    elif len(gl) == len(ticks) - 1:
        base = gl[-1] + step_px
    else:
        raise SystemExit(
            f"检测到 {len(gl)} 条网格线，但 --ticks 给了 {len(ticks)} 个刻度。"
            "请核对 --region 或补全/删去 --ticks 中未画的刻度。"
        )
    top_val, bot_val = ticks[0], ticks[-1]
    px_val = (top_val - bot_val) / (base - gl[0])

    def value_at(edge: float) -> float:
        return bot_val + (top_val - bot_val) * (base - edge) / (base - gl[0])

    edges = [b[3] for b in bars] if not args.no_subpixel else [float(b[2]) for b in bars]
    delta = 0.0
    if not args.no_calibrate and bars:
        v1 = value_at(edges[0])
        delta = (v1 - top_val) / px_val
        print(
            f"自校准：首柱读数 {v1:.6g}，最上刻度 {top_val:g}，"
            f"偏移 {delta:+.2f} 像素 → 所有柱统一平移 {delta:+.2f} 像素"
        )
        if abs(delta) > 3:
            print("  ⚠ 偏移超过 3 像素，首柱可能并不在最上刻度线，不要用这次自校准；请改用 --no-calibrate")
    else:
        print("未做自校准（--no-calibrate 或无柱）")

    print(f"网格线行 {gl}，推得 0 基线行 {base:.1f}")
    print(f"1 像素 ≈ {px_val:.3g}（这就是本图的读数分辨率；比它更细的位数是假的）")
    print(f"{'柱':>4} {'x 范围':>12} {'柱顶行':>7} {'亚像素边沿':>11} {'换算值':>12}")
    for i, (cx0, cx1, top, _edge) in enumerate(bars, 1):
        edge = edges[i - 1] + delta
        v = value_at(edge)
        edge_txt = f"{edge:.2f}" if not args.no_subpixel else "（整数）"
        print(f"{i:>4} {f'{cx0}-{cx1}':>12} {top:>7} {edge_txt:>11} {sigfig(v, args.sig):>12}")

    print(
        f"\n共 {len(bars)} 根柱。登记进「L2 读图记录」时备注写清："
        f"「按刻度 {','.join(f'{t:g}' for t in ticks)} 线性插值量测柱顶"
        + ("（50% 亮度边沿亚像素定位，已用首柱与最上刻度线自校准" if not args.no_calibrate else "")
        + f"），±1 像素 ≈ ±{px_val:.2g}」。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
