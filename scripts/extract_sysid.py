#!/usr/bin/env python3
"""L1：系统辨识类实验的指标提取（**不绘图**，图一律走 L2 贴图）。

与 `extract_metrics.py`（阶跃响应类）互补，本脚本覆盖四类数据：
    mseq  伪随机/M 序列输入输出（2 列：输入, 输出）
    bode  数值频率特性对比（5 列：频率, 幅值A, 相位A, 幅值B, 相位B）
    dc    纯直流偏置响应（2 列：速度, 位置脉冲）
    sine  直流偏置+正弦响应（2 个文件：指令/速度、速度/位置脉冲）

产出可直接粘进 `指标卡片.md` 的表格行，含数据文件 sha256 前 8 位，便于追溯。
**算不出来的指标一律输出【待补】并写明原因，不许给估算值。**

依赖：numpy（dsh runtime Python 自带；必须显式指定该解释器，见
`references/运行环境适配.md` §3.1，不要写 `python`）。

用法示例：
    & $py scripts\\extract_sysid.py mseq --input ideneDataTemp_Axis_1.txt --ts 0.01
    & $py scripts\\extract_sysid.py bode --file modelBodeCompare_Axis_1.txt
    & $py scripts\\extract_sysid.py dc   --velpos ideneDataVelPos_Axis_1zhiliu.txt --ts 0.01
    & $py scripts\\extract_sysid.py sine --cmd ideneData_Axis_1.txt \\
          --velpos ideneDataVelPos_Axis_1.txt --dc-velpos ideneDataVelPos_Axis_1zhiliu.txt \\
          --ts 0.01 --freq-hz 1.0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

VERSION = "0.1"
TAIL_FRAC = 0.30          # 稳态值估计用末段比例
SETTLE_RATIO = 0.95       # 速度首次达到稳态值该比例即视为进入稳态段


class CannotExecute(Exception):
    pass


# ---------- 基础工具 ----------


def sha256_head(path: Path, n: int = 8) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def load(path: Path):
    import numpy as np

    if not path.exists():
        raise CannotExecute(f"文件不存在：{path}")
    try:
        arr = np.loadtxt(path)
    except Exception as exc:  # noqa: BLE001
        raise CannotExecute(f"读取失败 {path}：{exc}") from exc
    if arr.ndim == 1:
        arr = arr[:, None]
    if arr.shape[1] < 2:
        raise CannotExecute(f"{path.name} 只有 {arr.shape[1]} 列，本脚本至少需要 2 列")
    return arr


def fmt(v, sig: int = 4) -> str:
    if v is None:
        return "【待补】"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "【待补】"
    if f == 0:
        return "0"
    return f"{f:.{sig}g}"


def rows_to_md(rows: list[tuple[str, str, str, str, str, str, str]], start: int = 1) -> list[str]:
    """(指标, 数值, 单位, 来源, 精度, 备注) -> 指标表行"""
    out = []
    for i, (name, val, unit, src, prec, note) in enumerate(rows, start):
        out.append(f"| M{i:02d} | {name} | {val} | {unit} | {src} | {prec} | {note} |")
    return out


def settle_start(v, ratio: float = SETTLE_RATIO, tail_frac: float = TAIL_FRAC):
    """返回 (稳态段起始下标, 稳态值估计)。数据太短则返回 (0, 均值)。"""
    import numpy as np

    v = np.asarray(v, float)
    n = len(v)
    if n < 20:
        return 0, float(np.mean(v))
    ss = float(np.mean(v[int(n * (1 - tail_frac)) :]))
    if abs(ss) < 1e-12:
        return 0, ss
    idx = int(np.argmax(v >= ratio * ss))
    return idx, ss


def pearson(a, b):
    import numpy as np

    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if len(a) < 3:
        return None
    sa, sb = a.std(), b.std()
    if sa < 1e-12 or sb < 1e-12:
        return None
    return float(np.mean((a - a.mean()) * (b - b.mean())) / (sa * sb))


def rmse(a, b):
    import numpy as np

    a = np.asarray(a, float)
    b = np.asarray(b, float)
    if len(a) < 1:
        return None
    return float(np.sqrt(np.mean((a - b) ** 2)))


def fit_sine(t, y, freq_hz):
    """最小二乘拟合 y = c + A*sin(2*pi*f*t + phi)。返回 (A, phi_deg, c, 残差RMS)。"""
    import numpy as np

    t = np.asarray(t, float)
    y = np.asarray(y, float)
    w = 2 * np.pi * freq_hz
    M = np.column_stack([np.sin(w * t), np.cos(w * t), np.ones(len(t))])
    coef, *_ = np.linalg.lstsq(M, y, rcond=None)
    a, b, c = coef
    amp = float(np.hypot(a, b))
    phi = float(np.degrees(np.arctan2(b, a)))
    res = float(np.sqrt(np.mean((y - M @ coef) ** 2)))
    return amp, phi, float(c), res


def wrap180(deg):
    d = (deg + 180.0) % 360.0 - 180.0
    return d


# ---------- mseq ----------


def cmd_mseq(args) -> dict:
    import numpy as np

    p = Path(args.input)
    arr = load(p)
    u, y = arr[:, 0], arr[:, 1]
    n = len(u)
    ts = args.ts
    out: dict = {"file": p.name, "sha8": sha256_head(p), "rows": n, "ts": ts}

    out["duration_s"] = n * ts if ts else None
    out["u_abs_max"] = float(np.max(np.abs(u)))
    out["u_rms"] = float(np.sqrt(np.mean(u**2)))
    out["u_mean"] = float(np.mean(u))
    out["y_rms"] = float(np.sqrt(np.mean(y**2)))
    out["y_mean"] = float(np.mean(y))
    out["y_pp"] = float(np.max(y) - np.min(y))

    # 级数推断：M 序列长度 = 2^n - 1
    order = None
    if n + 1 > 0 and (n + 1) & (n) == 0:
        order = int(np.log2(n + 1))
    out["order_inferred"] = order
    out["order_basis"] = f"行数 {n} + 1 = {n + 1} 为 2 的整数次幂" if order else "行数+1 不是 2 的整数次幂，无法按 M 序列推断级数"

    # 经验频率特性：H = Y/U，只取 |U| 显著高于中位数的谱线
    frf = {}
    if ts:
        U = np.fft.rfft(u)
        Y = np.fft.rfft(y)
        freqs = np.fft.rfftfreq(n, d=ts)
        mag_u = np.abs(U)
        thr = np.median(mag_u) * 3.0
        sel = np.where(mag_u > thr)[0]
        sel = sel[sel > 0]
        if len(sel):
            H = Y[sel] / U[sel]
            frf["n_lines"] = int(len(sel))
            frf["f_min"] = float(freqs[sel].min())
            frf["f_max"] = float(freqs[sel].max())
            frf["mag_db"] = 20 * np.log10(np.abs(H))
            frf["phase_deg"] = np.degrees(np.angle(H))
            frf["freqs"] = freqs[sel]
            out["frf"] = frf
    out["frf_note"] = "经验频率特性由 FFT 比值 Y/U 得到，仅在 |U| 高于中位数 3 倍的谱线上取值"
    return out


# ---------- bode ----------


def cmd_bode(args) -> dict:
    import numpy as np

    p = Path(args.file)
    arr = load(p)
    if arr.shape[1] < 5:
        raise CannotExecute(f"{p.name} 只有 {arr.shape[1]} 列，bode 模式需要 5 列（频率, 幅值A, 相位A, 幅值B, 相位B）")
    f, magA, phA, magB, phB = (arr[:, i] for i in range(5))
    out: dict = {"file": p.name, "sha8": sha256_head(p), "rows": len(f)}
    out["f_min"] = float(f.min())
    out["f_max"] = float(f.max())
    out["df"] = float(np.median(np.diff(f)))
    out["mag_corr"] = pearson(magA, magB)
    out["mag_rmse"] = rmse(magA, magB)
    out["ph_corr"] = pearson(phA, phB)
    out["ph_rmse"] = rmse(phA, phB)
    out["ph_corr_note"] = "相位为周期量，本相关系数按原始数值计算，未做圆周展开，解读时需注意 ±180° 跳变"
    out["magA_range"] = [float(magA.min()), float(magA.max())]
    out["magB_range"] = [float(magB.min()), float(magB.max())]
    out["dc_magA"] = float(magA[0])
    out["dc_magB"] = float(magB[0])
    out["dc_phaseA"] = float(phA[0])
    out["dc_phaseB"] = float(phB[0])
    if args.probe_freq:
        for fq in args.probe_freq:
            i = int(np.argmin(np.abs(f - fq)))
            out.setdefault("probe", []).append({
                "ask_hz": fq, "f_hz": float(f[i]),
                "magA": float(magA[i]), "phA": float(phA[i]),
                "magB": float(magB[i]), "phB": float(phB[i]),
            })
    out["series"] = {"A": args.label_a, "B": args.label_b}
    return out


# ---------- dc ----------


def build_pos_speed_table(pos, vel, pulse_per_deg: float, bin_deg: float):
    """位置(脉冲) -> 角度(度) -> 速度均值表。返回 (分箱中心, 分箱速度均值, 每箱样本数)。"""
    import numpy as np

    ang = (np.asarray(pos, float) / pulse_per_deg) % 360.0
    vel = np.asarray(vel, float)
    nb = int(round(360.0 / bin_deg))
    centers, means, counts = [], [], []
    for k in range(nb):
        lo, hi = k * bin_deg, (k + 1) * bin_deg
        m = (ang >= lo) & (ang < hi)
        if m.sum() == 0:
            continue
        centers.append(float((lo + hi) / 2))
        means.append(float(vel[m].mean()))
        counts.append(int(m.sum()))
    return centers, means, counts


def cmd_dc(args) -> dict:
    import numpy as np

    p = Path(args.velpos)
    arr = load(p)
    vel, pos = arr[:, 0], arr[:, 1]
    n = len(vel)
    out: dict = {"file": p.name, "sha8": sha256_head(p), "rows": n, "ts": args.ts}

    # 脉冲当量标定：k = dpos / (ts * v)
    if args.ts:
        dpos = np.diff(pos)
        vmid = (vel[:-1] + vel[1:]) / 2
        ok = np.abs(vmid) > 1e-6
        if ok.sum() > 10:
            k = dpos[ok] / (args.ts * vmid[ok])
            out["pulse_per_deg_median"] = float(np.median(k))
            out["pulse_per_deg_p10"] = float(np.percentile(k, 10))
            out["pulse_per_deg_p90"] = float(np.percentile(k, 90))
            out["pulse_per_deg_note"] = "由 Δ位置/(Ts×速度) 逐点计算后取中位数；与 1 脉冲=1 度 的一致性即标定结论"

    i0, ss = settle_start(vel)
    out["settle_index"] = i0
    out["settle_time_s"] = i0 * args.ts if args.ts else None
    seg = vel[i0:]
    out["ss_mean"] = float(np.mean(seg))
    out["ss_std"] = float(np.std(seg))
    out["ss_min"] = float(np.min(seg))
    out["ss_max"] = float(np.max(seg))
    out["ss_pp"] = float(np.max(seg) - np.min(seg))

    ppd = args.pulse_per_deg or out.get("pulse_per_deg_median") or 1.0
    out["pulse_per_deg_used"] = float(ppd)
    centers, means, counts = build_pos_speed_table(pos[i0:], vel[i0:], ppd, args.bin_deg)
    out["pos_speed_bins"] = int(len(centers))
    out["pos_speed_bin_deg"] = args.bin_deg
    if means:
        out["pos_speed_mean_min"] = float(np.min(means))
        out["pos_speed_mean_max"] = float(np.max(means))
        out["pos_speed_spread"] = float(np.max(means) - np.min(means))
        out["pos_speed_spread_pct"] = float((np.max(means) - np.min(means)) / np.mean(means) * 100.0)
        out["pos_speed_table"] = {"center_deg": centers, "mean_vel": means, "count": counts}
    out["cmd_note"] = "本模式只读速度/位置两列；直流指令值请由同学在指标卡片工况条件里填写"
    return out


# ---------- sine ----------


def find_sine_segment(u, eps: float = 1e-6):
    """正弦段 = 指令偏离其直流中位数的第一个到最后一个采样点。

    上位机导出的「直流偏置+正弦」记录通常前面是一段纯直流，正弦只在后半段；
    用速度的稳态起点定窗会落进直流段，得到完全错误的幅值与相位。
    """
    import numpy as np

    u = np.asarray(u, float)
    dc = float(np.median(u))
    idx = np.where(np.abs(u - dc) > eps)[0]
    if len(idx) == 0:
        return None, dc
    return (int(idx[0]), int(idx[-1])), dc


def cmd_sine(args) -> dict:
    import numpy as np

    pc, pv, pd = Path(args.cmd), Path(args.velpos), Path(args.dc_velpos)
    ac, av, ad = load(pc), load(pv), load(pd)
    cmdv, vel_c = ac[:, 0], ac[:, 1]
    vel_v, pos = av[:, 0], av[:, 1]
    out: dict = {
        "cmd_file": pc.name, "cmd_sha8": sha256_head(pc),
        "velpos_file": pv.name, "velpos_sha8": sha256_head(pv),
        "dc_file": pd.name, "dc_sha8": sha256_head(pd),
        "rows": len(cmdv), "ts": args.ts,
    }
    if len(cmdv) != len(vel_v):
        out["length_mismatch"] = f"指令文件 {len(cmdv)} 行 vs 速度位置文件 {len(vel_v)} 行"

    m = min(len(vel_c), len(vel_v))
    out["vel_consistency_maxdiff"] = float(np.max(np.abs(vel_c[:m] - vel_v[:m])))

    seg, dc_level = find_sine_segment(cmdv)
    if seg is None:
        out["note"] = "指令列全程恒定，找不到正弦段；本组正弦指标一律【待补】"
        return out
    s0, s1 = seg
    out["dc_level_cmd"] = dc_level
    out["sin_segment_start"] = s0
    out["sin_segment_end"] = s1
    out["sin_segment_rows"] = s1 - s0 + 1
    out["sin_segment_seconds"] = (s1 - s0 + 1) * args.ts if args.ts else None

    # 频率：优先用同学给的 --freq-hz；否则由正弦段内指令上行过零间隔推
    seg_cmd_full = cmdv[s0 : s1 + 1]
    period_rows = None
    if args.freq_hz:
        out["freq_hz"] = float(args.freq_hz)
        out["freq_source"] = "同学指定（--freq-hz）"
        if args.ts:
            period_rows = 1.0 / (args.freq_hz * args.ts)
    elif args.ts:
        c = seg_cmd_full - np.mean(seg_cmd_full)
        zc = np.where((c[:-1] < 0) & (c[1:] >= 0))[0]
        if len(zc) >= 2:
            period_rows = float(np.median(np.diff(zc)))
            out["freq_hz"] = 1.0 / (period_rows * args.ts)
            out["freq_source"] = f"由正弦段指令上行过零间隔中位数 {period_rows:.4g} 行 × Ts 推得"
        else:
            out["freq_hz"] = None
            out["freq_source"] = "正弦段内指令过零点不足，无法推频率"
    else:
        out["freq_hz"] = None
        out["freq_source"] = "未给 --ts 也未给 --freq-hz，频率无法确定"

    if not out.get("freq_hz"):
        out["note"] = "频率未知，正弦幅值与相位一律【待补】"
        return out

    # 分析窗：丢弃正弦段前 40%（含切入瞬态），保证剩余部分处于稳态
    a0 = s0 + int(0.4 * (s1 - s0 + 1))
    out["analysis_start"] = a0
    out["analysis_rows"] = s1 - a0 + 1
    if period_rows:
        out["periods_used"] = (s1 - a0 + 1) / period_rows
        if out["periods_used"] < 2:
            out["warnings"] = [
                f"分析窗只剩 {out['periods_used']:.2f} 个周期，不足 2 个；"
                "相位与幅值估计可能受瞬态污染，建议加长正弦时长后重测"
            ]

    seg_cmd = cmdv[a0 : s1 + 1]
    seg_vel = vel_v[a0 : s1 + 1]
    seg_pos = pos[a0 : s1 + 1]

    out["cmd_min"] = float(np.min(seg_cmd_full))
    out["cmd_max"] = float(np.max(seg_cmd_full))
    out["cmd_pp_half"] = float((np.max(seg_cmd_full) - np.min(seg_cmd_full)) / 2)
    out["cmd_mean"] = float(np.mean(seg_cmd))
    out["vel_mean"] = float(np.mean(seg_vel))
    out["vel_std"] = float(np.std(seg_vel))
    out["vel_pp"] = float(np.max(seg_vel) - np.min(seg_vel))

    t = np.arange(len(seg_vel)) * (args.ts or 1.0)
    f = out["freq_hz"]

    a_in, phi_in, c_in, res_in = fit_sine(t, seg_cmd, f)
    out["cmd_fit_amp"] = a_in
    out["cmd_fit_phase_deg"] = phi_in
    out["cmd_fit_offset"] = c_in
    out["cmd_fit_resid"] = res_in

    a_raw, phi_raw, c_raw, res_raw = fit_sine(t, seg_vel, f)
    out["vel_raw_fit_amp"] = a_raw
    out["vel_raw_fit_phase_deg"] = phi_raw
    out["vel_raw_fit_offset"] = c_raw
    out["vel_raw_fit_resid"] = res_raw

    # 扣除直流偏置响应：按位置查直流稳态位置-速度表
    dvel, dpos = ad[:, 0], ad[:, 1]
    j0, _ = settle_start(dvel)
    ppd = args.pulse_per_deg
    if ppd is None:
        if args.ts:
            dp = np.diff(dpos)
            vm = (dvel[:-1] + dvel[1:]) / 2
            ok = np.abs(vm) > 1e-6
            ppd = float(np.median(dp[ok] / (args.ts * vm[ok]))) if ok.sum() > 10 else 1.0
        else:
            ppd = 1.0
    out["pulse_per_deg_used"] = float(ppd)
    centers, means, counts = build_pos_speed_table(dpos[j0:], dvel[j0:], ppd, args.bin_deg)
    out["dc_bins"] = int(len(centers))
    if not centers:
        out["note"] = "直流组位置-速度表为空，无法做扣除；偏差信号【待补】"
        return out
    out["dc_pos_speed_spread"] = float(np.max(means) - np.min(means))

    ang = (seg_pos / ppd) % 360.0
    table_ang = np.asarray(centers, float)
    table_vel = np.asarray(means, float)
    order = np.argsort(table_ang)
    ta, tv = table_ang[order], table_vel[order]
    ta_ext = np.concatenate([ta - 360.0, ta, ta + 360.0])
    tv_ext = np.concatenate([tv, tv, tv])
    dc_vel_at = np.interp(ang, ta_ext, tv_ext)
    dev = seg_vel - dc_vel_at
    out["dev_mean"] = float(np.mean(dev))
    out["dev_std"] = float(np.std(dev))

    a_out, phi_out, c_out, res_out = fit_sine(t, dev, f)
    out["dev_fit_amp"] = a_out
    out["dev_fit_phase_deg"] = phi_out
    out["dev_fit_resid"] = res_out

    if a_in > 0 and a_out > 0:
        out["gain_db"] = float(20 * np.log10(a_out / a_in))
        out["phase_lag_deg"] = float(wrap180(phi_out - phi_in))
    else:
        out["gain_db"] = None
        out["phase_lag_deg"] = None

    # 与 Bode 模型对比
    if args.bode:
        pb = Path(args.bode)
        ab = load(pb)
        if ab.shape[1] >= 5:
            fb = ab[:, 0]
            i = int(np.argmin(np.abs(fb - f)))
            out["bode_file"] = pb.name
            out["bode_sha8"] = sha256_head(pb)
            out["bode_f_used"] = float(fb[i])
            out["bode_magA"] = float(ab[i, 1])
            out["bode_phA"] = float(ab[i, 2])
            out["bode_magB"] = float(ab[i, 3])
            out["bode_phB"] = float(ab[i, 4])
            if out["gain_db"] is not None:
                out["bode_diff_A_db"] = float(out["gain_db"] - out["bode_magA"])
                out["bode_diff_B_db"] = float(out["gain_db"] - out["bode_magB"])
            if out["phase_lag_deg"] is not None:
                out["bode_phdiff_A_deg"] = float(wrap180(out["phase_lag_deg"] - out["bode_phA"]))
                out["bode_phdiff_B_deg"] = float(wrap180(out["phase_lag_deg"] - out["bode_phB"]))
    return out


# ---------- 输出 ----------


def emit_mseq(r: dict) -> list[str]:
    rows = [
        ("伪随机数据行数", fmt(r["rows"]), "行", "L1 脚本", "计算值", f"{r['file']} sha8={r['sha8']}"),
        ("伪随机段时长", fmt(r["duration_s"]), "s", "L1 脚本", "计算值", f"行数×Ts，Ts={fmt(r['ts'])} s"),
        ("输入幅值", fmt(r["u_abs_max"]), "指令单位", "L1 脚本", "计算值", "输入列最大绝对值"),
        ("输入均方根", fmt(r["u_rms"]), "指令单位", "L1 脚本", "计算值", "—"),
        ("输出均方根", fmt(r["y_rms"]), "输出单位", "L1 脚本", "计算值", "—"),
        ("输出峰峰值", fmt(r["y_pp"]), "输出单位", "L1 脚本", "计算值", "—"),
        ("M 序列级数", fmt(r["order_inferred"]) if r["order_inferred"] else "【待补】", "—", "L1 脚本", "推断值",
         r["order_basis"] + "；须同学确认"),
    ]
    return rows_to_md(rows)


def emit_bode(r: dict) -> list[str]:
    rows = [
        ("频率特性点数", fmt(r["rows"]), "点", "L1 脚本", "计算值", f"{r['file']} sha8={r['sha8']}"),
        ("频率范围下限", fmt(r["f_min"]), "Hz", "L1 脚本", "计算值", "—"),
        ("频率范围上限", fmt(r["f_max"]), "Hz", "L1 脚本", "计算值", "—"),
        ("频率分辨率", fmt(r["df"]), "Hz", "L1 脚本", "计算值", "相邻频点间隔中位数"),
        ("幅值相关系数", fmt(r["mag_corr"]), "—", "L1 脚本", "计算值", f"{r['series']['A']} vs {r['series']['B']}"),
        ("幅值均方根误差", fmt(r["mag_rmse"]), "dB", "L1 脚本", "计算值", f"{r['series']['A']} vs {r['series']['B']}"),
        ("相位相关系数", fmt(r["ph_corr"]), "—", "L1 脚本", "计算值", r["ph_corr_note"]),
        ("相位均方根误差", fmt(r["ph_rmse"]), "°", "L1 脚本", "计算值", "—"),
        ("最低频点幅值 A", fmt(r["dc_magA"]), "dB", "L1 脚本", "计算值", f"{r['series']['A']}，f={fmt(r['f_min'])} Hz"),
        ("最低频点幅值 B", fmt(r["dc_magB"]), "dB", "L1 脚本", "计算值", f"{r['series']['B']}，f={fmt(r['f_min'])} Hz"),
    ]
    for pr in r.get("probe", []):
        rows.append((f"探针频点幅值 A", fmt(pr["magA"]), "dB", "L1 脚本", "计算值", f"f={fmt(pr['f_hz'])} Hz（请求 {fmt(pr['ask_hz'])} Hz）"))
        rows.append((f"探针频点幅值 B", fmt(pr["magB"]), "dB", "L1 脚本", "计算值", f"f={fmt(pr['f_hz'])} Hz"))
        rows.append((f"探针频点相位 A", fmt(pr["phA"]), "°", "L1 脚本", "计算值", f"f={fmt(pr['f_hz'])} Hz"))
        rows.append((f"探针频点相位 B", fmt(pr["phB"]), "°", "L1 脚本", "计算值", f"f={fmt(pr['f_hz'])} Hz"))
    return rows_to_md(rows)


def emit_dc(r: dict) -> list[str]:
    rows = [
        ("直流组数据行数", fmt(r["rows"]), "行", "L1 脚本", "计算值", f"{r['file']} sha8={r['sha8']}"),
        ("脉冲当量标定值", fmt(r.get("pulse_per_deg_median")), "脉冲/度", "L1 脚本", "计算值", r.get("pulse_per_deg_note", "—")),
        ("进入稳态时刻", fmt(r.get("settle_time_s")), "s", "L1 脚本", "计算值", "速度首次达到稳态值 95%"),
        ("稳态速度均值", fmt(r["ss_mean"]), "°/s", "L1 脚本", "计算值", "稳态段"),
        ("稳态速度标准差", fmt(r["ss_std"]), "°/s", "L1 脚本", "计算值", "稳态段"),
        ("稳态速度极差", fmt(r["ss_pp"]), "°/s", "L1 脚本", "计算值", "稳态段最大减最小"),
        ("位置-速度分箱数", fmt(r.get("pos_speed_bins")), "箱", "L1 脚本", "计算值", f"每箱 {fmt(r.get('pos_speed_bin_deg'))} 度"),
        ("位置-速度均值极差", fmt(r.get("pos_speed_spread")), "°/s", "L1 脚本", "计算值", "各位置分箱速度均值之差，表征位置相关非线性"),
        ("位置-速度均值极差占比", fmt(r.get("pos_speed_spread_pct")), "%", "L1 脚本", "计算值", "相对全周平均速度"),
    ]
    return rows_to_md(rows)


def emit_sine(r: dict) -> list[str]:
    tag = r.get("label", "")
    if r.get("note") and not r.get("freq_hz"):
        return rows_to_md([
            (f"正弦组{tag}", "【待补】", "—", "L1 脚本", "—", r["note"]),
        ])
    rows = [
        (f"正弦组数据行数{tag}", fmt(r["rows"]), "行", "L1 脚本", "计算值", f"指令 {r['cmd_file']} sha8={r['cmd_sha8']}"),
        ("两文件速度列最大偏差", fmt(r.get("vel_consistency_maxdiff")), "°/s", "L1 脚本", "计算值", "指令文件与速度位置文件的速度列一致性"),
        ("正弦段起始行", fmt(r.get("sin_segment_start")), "行", "L1 脚本", "计算值", "指令首次偏离直流中位数处；此前为纯直流段"),
        ("正弦段行数", fmt(r.get("sin_segment_rows")), "行", "L1 脚本", "计算值", "—"),
        ("分析窗起始行", fmt(r.get("analysis_start")), "行", "L1 脚本", "计算值", "丢弃正弦段前 40% 以避开切入瞬态"),
        ("分析窗周期数", fmt(r.get("periods_used")), "周期", "L1 脚本", "计算值", "不足 2 个周期时幅值/相位不可靠"),
        ("激励频率", fmt(r.get("freq_hz")), "Hz", "L1 脚本", "计算值", r.get("freq_source", "—")),
        ("指令峰峰值之半", fmt(r.get("cmd_pp_half")), "指令单位", "L1 脚本", "计算值", "正弦段最大减最小的一半"),
        ("指令基波幅值", fmt(r.get("cmd_fit_amp")), "指令单位", "L1 脚本", "计算值", "分析窗正弦拟合"),
        ("指令直流偏置", fmt(r.get("cmd_fit_offset")), "指令单位", "L1 脚本", "计算值", "分析窗正弦拟合"),
        ("稳态速度均值", fmt(r.get("vel_mean")), "°/s", "L1 脚本", "计算值", "分析窗"),
        ("偏差信号标准差", fmt(r.get("dev_std")), "°/s", "L1 脚本", "计算值", "扣除直流位置-速度表后"),
        ("正弦响应幅值", fmt(r.get("dev_fit_amp")), "°/s", "L1 脚本", "计算值", "偏差信号正弦拟合"),
        ("幅频特性", fmt(r.get("gain_db")), "dB", "L1 脚本", "计算值", "20·lg(响应基波幅值/指令基波幅值)"),
        ("相位滞后", fmt(r.get("phase_lag_deg")), "°", "L1 脚本", "计算值", "响应相位减指令相位，已折到 ±180°"),
    ]
    if "bode_magA" in r:
        rows += [
            ("Bode 模型幅值 A", fmt(r["bode_magA"]), "dB", "L1 脚本", "计算值", f"f={fmt(r['bode_f_used'])} Hz"),
            ("Bode 模型幅值 B", fmt(r["bode_magB"]), "dB", "L1 脚本", "计算值", f"f={fmt(r['bode_f_used'])} Hz"),
            ("实测与 Bode A 幅值差", fmt(r.get("bode_diff_A_db")), "dB", "L1 脚本", "计算值", "实测幅频减模型 A"),
            ("实测与 Bode B 幅值差", fmt(r.get("bode_diff_B_db")), "dB", "L1 脚本", "计算值", "实测幅频减模型 B"),
            ("实测与 Bode A 相位差", fmt(r.get("bode_phdiff_A_deg")), "°", "L1 脚本", "计算值", "实测相位减模型 A"),
            ("实测与 Bode B 相位差", fmt(r.get("bode_phdiff_B_deg")), "°", "L1 脚本", "计算值", "实测相位减模型 B"),
        ]
    return rows_to_md(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="L1 系统辨识类指标提取（不绘图）")
    sub = ap.add_subparsers(dest="mode", required=True)

    m = sub.add_parser("mseq", help="伪随机/M 序列输入输出")
    m.add_argument("--input", required=True)
    m.add_argument("--ts", type=float, default=None, help="采样周期(s)；缺省则时长与频率特性【待补】")
    m.add_argument("--json", action="store_true")

    b = sub.add_parser("bode", help="数值频率特性对比（5 列）")
    b.add_argument("--file", required=True)
    b.add_argument("--label-a", default="序列A")
    b.add_argument("--label-b", default="序列B")
    b.add_argument("--probe-freq", type=float, action="append", help="要读数的频点(Hz)，可重复")
    b.add_argument("--json", action="store_true")

    d = sub.add_parser("dc", help="纯直流偏置响应（速度, 位置脉冲）")
    d.add_argument("--velpos", required=True)
    d.add_argument("--ts", type=float, default=None)
    d.add_argument("--pulse-per-deg", type=float, default=None, help="缺省用数据标定值")
    d.add_argument("--bin-deg", type=float, default=5.0)
    d.add_argument("--json", action="store_true")

    s = sub.add_parser("sine", help="直流偏置+正弦响应")
    s.add_argument("--cmd", required=True, help="指令/速度文件")
    s.add_argument("--velpos", required=True, help="速度/位置脉冲文件")
    s.add_argument("--dc-velpos", required=True, help="同补偿状态的纯直流速度/位置文件")
    s.add_argument("--ts", type=float, default=None)
    s.add_argument("--freq-hz", type=float, default=None)
    s.add_argument("--pulse-per-deg", type=float, default=None)
    s.add_argument("--bin-deg", type=float, default=5.0)
    s.add_argument("--bode", default=None, help="用于对照的 5 列频率特性文件")
    s.add_argument("--label", default="", help="指标名后缀，便于区分多组")
    s.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    try:
        if args.mode == "mseq":
            r, emit = cmd_mseq(args), emit_mseq
        elif args.mode == "bode":
            r, emit = cmd_bode(args), emit_bode
        elif args.mode == "dc":
            r, emit = cmd_dc(args), emit_dc
        else:
            r, emit = cmd_sine(args), emit_sine
    except CannotExecute as exc:
        print(f"无法执行：{exc}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        print(json.dumps({"version": VERSION, "mode": args.mode, "result": r}, ensure_ascii=False, indent=2, default=float))
        return 0

    print(f"<!-- 由 extract_sysid.py v{VERSION} ({args.mode}) 生成，粘贴进 指标卡片.md；编号请按卡片现有序号调整 -->")
    print("指标表行（列：指标ID | 指标 | 数值 | 单位 | 来源 | 精度/有效数字 | 备注）")
    print("\n".join(emit(r)))
    print()
    for w in r.get("warnings", []) or []:
        print(f"警告：{w}")
    if r.get("note"):
        print(f"注意：{r['note']}")
    print("提示：以上为脚本计算值（L1）。请同学逐项确认后再写入指标卡片；")
    print("      标【待补】的项不得用估算值替换。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
