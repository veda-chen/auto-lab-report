#!/usr/bin/env python3
"""与往年报告的相似度检查（简报 6.11）。

阈值沿用原值，**不调**：

    revise = sequence_ratio >= 0.45 or line_ratio >= 0.25 or ngram_ratio >= 0.35

- sequence_ratio：整体字符序列相似度（difflib.SequenceMatcher，已去空白）
- line_ratio   ：逐行完全相同的非空行数 / 草稿非空行数
- ngram_ratio  ：草稿 5-gram 与基线的重合比例

命中任一即判「需改写」。这是**保护性下限**，不是质量指标：低于阈值只代表没有整段照抄。
没有基线时不调用本脚本，直接记 UNVERIFIED。

退出码：0 未超阈值 / 1 需改写 / 2 无法执行（缺基线、读不了文件、缺依赖）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

SEQ_THRESHOLD = 0.45
LINE_THRESHOLD = 0.25
NGRAM_THRESHOLD = 0.35
NGRAM_N = 5


class CannotExecute(Exception):
    """无法执行（缺基线 / 缺依赖 / 读不了），调用方应记 UNVERIFIED。"""


def read_text(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise CannotExecute(f"文件不存在：{p}")
    if p.suffix.lower() == ".docx":
        try:
            import docx  # type: ignore
        except ImportError as exc:  # pragma: no cover - 取决于运行环境
            raise CannotExecute(
                "读取 docx 需要 python-docx；请按 references/运行环境适配.md §3.1 "
                "显式指定 runtime Python（不要写 python）"
            ) from exc
        doc = docx.Document(str(p))
        parts = [para.text for para in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" ".join(cell.text for cell in row.cells))
        return "\n".join(parts)
    return p.read_text(encoding="utf-8", errors="replace")


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text)


def nonempty_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def ngrams(text: str, n: int = NGRAM_N) -> set[str]:
    t = normalize(text)
    if len(t) < n:
        return set()
    return {t[i : i + n] for i in range(len(t) - n + 1)}


def ratios(draft: str, baseline: str) -> tuple[float, float, float]:
    seq = SequenceMatcher(None, normalize(draft), normalize(baseline)).ratio()

    d_lines, b_lines = nonempty_lines(draft), nonempty_lines(baseline)
    if d_lines:
        cd, cb = Counter(d_lines), Counter(b_lines)
        same = sum(min(cd[k], cb[k]) for k in cd)
        line = same / len(d_lines)
    else:
        line = 0.0

    d_ng, b_ng = ngrams(draft), ngrams(baseline)
    ng = (len(d_ng & b_ng) / len(d_ng)) if d_ng else 0.0

    return seq, line, ng


def needs_revise(seq: float, line: float, ng: float) -> bool:
    return seq >= SEQ_THRESHOLD or line >= LINE_THRESHOLD or ng >= NGRAM_THRESHOLD


def collect_baselines(items: list[str]) -> list[Path]:
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            out.extend(sorted(x for x in p.rglob("*") if x.suffix.lower() in {".md", ".txt", ".docx"}))
        elif p.exists():
            out.append(p)
        else:
            raise CannotExecute(f"基线不存在：{p}")
    if not out:
        raise CannotExecute("没有可用的基线文件")
    return out


def compare(draft_path: str, baseline_items: list[str]) -> dict:
    draft = read_text(draft_path)
    results = []
    for b in collect_baselines(baseline_items):
        seq, line, ng = ratios(draft, read_text(b))
        results.append(
            {
                "baseline": str(b),
                "sequence_ratio": round(seq, 4),
                "line_ratio": round(line, 4),
                "ngram_ratio": round(ng, 4),
                "needs_revise": needs_revise(seq, line, ng),
            }
        )
    return {
        "draft": str(draft_path),
        "thresholds": {
            "sequence_ratio": SEQ_THRESHOLD,
            "line_ratio": LINE_THRESHOLD,
            "ngram_ratio": NGRAM_THRESHOLD,
            "ngram_n": NGRAM_N,
        },
        "results": results,
        "needs_revise": any(r["needs_revise"] for r in results),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="与往年报告的相似度检查（6.11）")
    ap.add_argument("--draft", required=True, help="本次草稿（md / txt / docx）")
    ap.add_argument(
        "--baseline",
        action="append",
        default=[],
        help="往年报告文件或目录，可重复传入",
    )
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    if not args.baseline:
        print("UNVERIFIED：未提供往年报告基线，相似度检查未执行。", file=sys.stderr)
        return 2

    try:
        report = compare(args.draft, args.baseline)
    except CannotExecute as exc:
        print(f"UNVERIFIED：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"草稿：{report['draft']}")
        print(
            f"阈值：sequence>={SEQ_THRESHOLD} / line>={LINE_THRESHOLD} / "
            f"ngram>={NGRAM_THRESHOLD}（n={NGRAM_N}）"
        )
        for r in report["results"]:
            flag = "需改写" if r["needs_revise"] else "未超阈值"
            print(
                f"  {r['baseline']}: sequence={r['sequence_ratio']} "
                f"line={r['line_ratio']} ngram={r['ngram_ratio']} → {flag}"
            )
        print("结论：" + ("需改写" if report["needs_revise"] else "未超阈值"))

    return 1 if report["needs_revise"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
