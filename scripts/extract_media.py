#!/usr/bin/env python3
"""L2 辅助：把 docx 里内嵌的截图**按文档顺序**抽出来，并记下每张图前后的文字。

为什么需要：同学的实验截图常常直接贴在 Word 里，正文几乎没有文字。
要引用「图 3」就必须先知道**哪张图是哪张**——只按文件名排序会把顺序打乱。
本脚本按 `w:body` 的真实顺序遍历，把每张图和它前后的文字段落一起登记，
产出 `贴图清单.md`，供阶段 2 建指标卡片的图表清单、阶段 4 引用图表。

**只做搬运，不做重画、不做美化、不改分辨率。** 图一律用同学的原图。

用法：
    & $py scripts\\extract_media.py --docx 2.docx --out 贴图
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

VERSION = "0.1"
A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class CannotExecute(Exception):
    pass


def para_text(p_el) -> str:
    return "".join(t.text or "" for t in p_el.iter(f"{W_NS}t")).strip()


def extract(docx_path: Path, out_dir: Path) -> dict:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise CannotExecute(
            "需要 python-docx；请按 references/运行环境适配.md §3.1 显式指定 runtime Python"
        ) from exc
    if not docx_path.exists():
        raise CannotExecute(f"docx 不存在：{docx_path}")

    doc = docx.Document(str(docx_path))
    out_dir.mkdir(parents=True, exist_ok=True)
    rels = doc.part.rels

    body = doc.element.body
    blocks = [el for el in body.iterchildren() if el.tag in (f"{W_NS}p", f"{W_NS}tbl")]

    # 先建立「段落 → 文字」序列，用于给图片找前后文
    seq: list[tuple[str, str]] = []
    for el in blocks:
        if el.tag == f"{W_NS}p":
            seq.append(("p", para_text(el)))
        else:
            seq.append(("tbl", ""))

    items: list[dict] = []
    n = 0
    for bi, el in enumerate(blocks):
        if el.tag != f"{W_NS}p":
            continue
        blips = el.findall(f".//{A_NS}blip")
        if not blips:
            continue
        before = next((seq[j][1] for j in range(bi - 1, -1, -1) if seq[j][1]), "")
        after = next((seq[j][1] for j in range(bi + 1, len(seq)) if seq[j][1]), "")
        for blip in blips:
            rid = blip.get(f"{R_NS}embed")
            if not rid or rid not in rels:
                continue
            part = rels[rid].target_part
            ext = Path(part.partname).suffix or ".png"
            n += 1
            name = f"shot{n:02d}{ext}"
            (out_dir / name).write_bytes(part.blob)
            w = h = None
            try:
                from PIL import Image

                with Image.open(out_dir / name) as im:
                    w, h = im.size
            except Exception:  # noqa: BLE001
                pass
            items.append({
                "no": n,
                "file": name,
                "block_index": bi,
                "text_before": before[:80],
                "text_after": after[:80],
                "width": w,
                "height": h,
            })

    return {
        "extract_version": VERSION,
        "docx": docx_path.name,
        "out_dir": str(out_dir),
        "count": len(items),
        "items": items,
    }


def to_markdown(r: dict) -> str:
    L: list[str] = []
    L.append("# 贴图清单（由 extract_media.py 生成）")
    L.append("")
    L.append(f"- 来源：`{r['docx']}`")
    L.append(f"- 输出目录：`{r['out_dir']}`")
    L.append(f"- 图片数：{r['count']}")
    L.append("")
    L.append("> 编号 `shotNN` 只是抽取顺序，**不是报告里的图号**。")
    L.append("> 报告的图号由指标卡片的「图表清单」决定，引用时必须写清「图 N = shotMM」。")
    L.append("")
    if not r["items"]:
        L.append("**没有抽到任何内嵌图片。**")
        L.append("")
        return "\n".join(L)
    L.append("| 序号 | 文件 | 尺寸 | 前置文字 | 后置文字 |")
    L.append("|---|---|---|---|---|")
    for it in r["items"]:
        size = f"{it['width']}×{it['height']}" if it["width"] else "—"
        L.append(
            f"| {it['no']} | `{it['file']}` | {size} | "
            f"{it['text_before'] or '—'} | {it['text_after'] or '—'} |"
        )
    L.append("")
    L.append("## 机器可读清单")
    L.append("")
    L.append("```json")
    L.append(json.dumps(r, ensure_ascii=False, indent=2))
    L.append("```")
    L.append("")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="按文档顺序抽取 docx 内嵌图片（L2 贴图用）")
    ap.add_argument("--docx", required=True)
    ap.add_argument("--out", default="贴图")
    ap.add_argument("--manifest", default=None, help="清单文件路径，默认 <out>/贴图清单.md")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    try:
        r = extract(Path(args.docx), out_dir)
    except CannotExecute as exc:
        print(f"无法执行：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0

    manifest = Path(args.manifest) if args.manifest else out_dir / "贴图清单.md"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(to_markdown(r), encoding="utf-8")
    print(f"已抽出 {r['count']} 张图到 {out_dir}")
    print(f"清单：{manifest}")
    if r["count"] == 0:
        print("提示：docx 里没有内嵌图片，可能是纯文字文档或图片以外链形式插入。")
        return 1
    print("提醒：抽出的图只是素材。引用前必须逐张确认它对应实验的哪一步，")
    print("      无法确认的图不得进图表清单，应在存疑层写明。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
