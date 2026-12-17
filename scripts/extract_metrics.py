#!/usr/bin/env python3
"""L1：从原始数据计算指标（**不绘图**，图一律走 L2 贴图）。

产出可直接粘进 `指标卡片.md` 的表格行，含数据文件 sha256，便于追溯。
**算不出来的指标一律输出【待补】并写明原因**，不许给估算值。

依赖：pandas / numpy（dsh runtime Python 自带；必须显式指定该解释器，见
`references/运行环境适配.md` §3.1，不要写 `python`）。

用法：
    & $py scripts\\extract_metrics.py --input run_03.csv --time-col t --value-col y --step 1.0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

VERSION = "0.1"


class CannotExecute(Exception):
    pass


def load_table(path: Path, sheet: str | None):
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover
        raise CannotExecute(
            "需要 pandas；请按 references/运行环境适配.md §3.1 显式指定 runtime Python"
        ) from exc
    if path.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
        return pd.read_excel(path, sheet_name=sheet)
    return pd.read_csv(path)


def sha256_head(path: Path, n: int = 8) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def fmt(v: float | None, sig: int = 4) -> str:
    if v is None:
        return "【待补】"
    if v == 0:
        return "0"
    return f"{v:.{sig}g}"


def crossing(t, y, level: float) -> float | None:
    """第一次穿越 level 的时间（线性插值）。"""
    import numpy as np

    above = y >= level
    if above.all() or (~above).all():
        return None
    idx = int(np.argmax(above))
    if idx == 0:
        return float(t[0])
    y0, y1 = float(y[idx - 1]), float(y[idx])
    t0, t1 = float(t[idx - 1]), float(t[idx])
    if y1 == y0:
        return t1
    return t0 + (level - y0) / (y1 - y0) * (t1 - t0)


def compute(t, y, step: float | None, band: float, lo: float, hi: float, setpoint: float | None) -> dict:
    import numpy as np

    t = np.asarray(t, dtype=float)
    y = np.asarray(y, dtype=float)
    n_input = len(y)
    nan_count = int(np.isnan(y).sum())
    valid = np.isfinite(t) & np.isfinite(y)
    if not valid.all():
        t = t[valid]
        y = y[valid]
    n = len(y)
    out: dict = {"n": n, "n_input": n_input, "nan": nan_count}
    if n < 10:
        raise CannotExecute(f"有效数据点只有 {n} 个，不足以计算指标")

    # Define time zero as the first valid sample. peak_time and settling are
    # reported relative to it instead of leaking an arbitrary timestamp origin.
    t_origin = float(t[0])
    out["t_origin"] = t_origin
    t = t - t_origin

    dt = np.diff(t)
    out["dt"] = float(np.median(dt)) if len(dt) else None
    out["t_end"] = float(t[-1])

    y0 = float(y[0])
    tail = y[int(n * 0.9) :]
    y_ss = float(np.mean(tail))
    spread = float(np.max(tail) - np.min(tail))
    amp = y_ss - y0
    out["y0"] = y0
    out["y_ss"] = y_ss
    out["amp"] = amp
    out["tail_spread"] = spread

    if abs(amp) < 1e-12:
        out["settled"] = False
        out["reason"] = "响应幅值为零（首尾无变化），无法计算动态指标"
        return out

    settled = spread <= band * abs(amp)
    out["settled"] = settled

    sign = 1.0 if amp > 0 else -1.0
    out["rise"] = None
    t_lo = crossing(t, y * sign, (y0 + lo * amp) * sign)
    t_hi = crossing(t, y * sign, (y0 + hi * amp) * sign)
    if t_lo is not None and t_hi is not None and t_hi >= t_lo:
        out["rise"] = t_hi - t_lo

    peak_idx = int(np.argmax(y * sign))
    out["peak"] = float(y[peak_idx])
    out["peak_time"] = float(t[peak_idx])
    over = (out["peak"] - y_ss) * sign / abs(amp) * 100.0
    out["overshoot"] = over if over > 0 else 0.0

    outside = np.abs(y - y_ss) > band * abs(amp)
    if outside.any():
        last = int(np.where(outside)[0][-1])
        if last >= n - 1:
            out["settling"] = None
            out["settling_reason"] = "末点仍在误差带外，未达稳态"
        else:
            out["settling"] = float(t[last + 1])
    else:
        out["settling"] = float(t[0])

    if setpoint is not None:
        out["sse"] = float(setpoint - y_ss)
        denom = step if step is not None else amp
        if denom == 0:
            out["sse_pct"] = None
            out["sse_pct_reason"] = "阶跃幅值为 0，无法计算相对误差"
        else:
            out["sse_pct"] = float(abs(setpoint - y_ss) / abs(denom) * 100.0)
    else:
        out["sse"] = None
        out["sse_reason"] = "未提供设定值（--setpoint）"

    out["step"] = step
    return out


def build_rows(m: dict, col: str, band: float, lo: float, hi: float) -> tuple[list[str], list[str]]:
    """返回 (指标表行, 工况条件行)。"""
    tag = "" if col == "" else f"（{col}）"
    rows: list[str] = []
    idx = 1

    def row(name: str, value: str, unit: str, note: str) -> None:
        nonlocal idx
        rows.append(f"| M{idx:02d} | {name}{tag} | {value} | {unit} | L1 脚本 | 计算值 | {note} |")
        idx += 1

    row("上升时间", fmt(m.get("rise")), "s", f"{int(lo * 100)}%–{int(hi * 100)}%")
    row("峰值", fmt(m.get("peak")), "—", "原始量纲")
    row("峰值时间", fmt(m.get("peak_time")), "s", "—")
    row("超调量", fmt(m.get("overshoot")), "%", "相对稳态变化量")
    if m.get("settled"):
        row("调节时间", fmt(m.get("settling")), "s", f"{band * 100:g}% 误差带")
        row("稳态值", fmt(m.get("y_ss")), "—", "末 10% 数据均值")
    else:
        row("调节时间", "【待补】", "s", m.get("settling_reason") or m.get("reason") or "未达稳态")
        row("稳态值", "【待补】", "—", "末 10% 数据仍在变化，未达稳态")
    if m.get("sse") is not None:
        row("稳态误差", fmt(m.get("sse")), "—", "设定值减稳态值")
        row("稳态误差百分比", fmt(m.get("sse_pct")), "%", "相对阶跃幅值")
    else:
        row("稳态误差", "【待补】", "—", m.get("sse_reason", "无法计算"))

    cond = []
    if m.get("dt") is not None:
        cond.append(f"| C01 | 采样周期{tag} | {fmt(m['dt'])} | s | L1 脚本 |")
    return rows, cond


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="L1 指标提取（不绘图）")
    ap.add_argument("--input", required=True, help="CSV / Excel 原始数据")
    ap.add_argument("--time-col", default=None, help="时间列名；缺省按行号等间隔处理")
    ap.add_argument("--value-col", action="append", required=True, help="响应列名，可重复")
    ap.add_argument("--sheet", default=None, help="Excel 工作表名")
    ap.add_argument("--step", type=float, default=None, help="阶跃幅值（用于百分比归一）")
    ap.add_argument("--setpoint", type=float, default=None, help="设定值（用于稳态误差）")
    ap.add_argument("--band", type=float, default=0.02, help="调节时间误差带，默认 0.02")
    ap.add_argument("--rise-low", type=float, default=0.1)
    ap.add_argument("--rise-high", type=float, default=0.9)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    path = Path(args.input)
    if not path.exists():
        print(f"无法执行：文件不存在 {path}", file=sys.stderr)
        return 2
    try:
        df = load_table(path, args.sheet)
    except CannotExecute as exc:
        print(f"无法执行：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"无法执行：读取失败 {exc}", file=sys.stderr)
        return 2

    import numpy as np

    if args.time_col:
        if args.time_col not in df.columns:
            print(f"无法执行：找不到时间列 {args.time_col}，现有列 {list(df.columns)}", file=sys.stderr)
            return 2
        t = df[args.time_col].to_numpy(dtype=float)
    else:
        t = np.arange(len(df), dtype=float)
        print("提示：未指定 --time-col，按行号等间隔处理，采样周期不可靠。", file=sys.stderr)

    results = {}
    for col in args.value_col:
        if col not in df.columns:
            print(f"无法执行：找不到响应列 {col}，现有列 {list(df.columns)}", file=sys.stderr)
            return 2
        y = df[col].to_numpy(dtype=float)
        try:
            results[col] = compute(t, y, args.step, args.band, args.rise_low, args.rise_high, args.setpoint)
        except CannotExecute as exc:
            print(f"无法执行：{exc}", file=sys.stderr)
            return 2

    digest = sha256_head(path)
    if args.json:
        print(json.dumps({"input": str(path), "sha256_head": digest, "version": VERSION, "results": results},
                         ensure_ascii=False, indent=2, default=float))
        return 0

    print(f"<!-- 由 extract_metrics.py v{VERSION} 生成，粘贴进 指标卡片.md；编号请按卡片现有序号调整 -->")
    print(f"数据文件：{path.name}  sha256 前 8 位：{digest}  行数：{len(df)}")
    print()
    print("指标表行（列：指标ID | 指标 | 数值 | 单位 | 来源 | 精度/有效数字 | 备注）")
    for col, m in results.items():
        rows, cond = build_rows(m, col if len(results) > 1 else "", args.band, args.rise_low, args.rise_high)
        print("\n".join(rows))
    print()
    print("工况条件行（列：条件ID | 项 | 值 | 单位 | 来源）")
    for col, m in results.items():
        _, cond = build_rows(m, col if len(results) > 1 else "", args.band, args.rise_low, args.rise_high)
        print("\n".join(cond))
    print()
    print("提示：以上为脚本计算值（L1）。请同学逐项确认后再写入指标卡片；")
    print("      标【待补】的项不得用估算值替换。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
