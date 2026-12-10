#!/usr/bin/env python3
"""阶段 1：探测课程 docx 模板，产出 `格式基线.md`。

为什么需要它：真实课程模板往往**没有** `{{正文}}` 锚点、也**没有**目录，
技能不能假设锚点式填充或目录域一定可用。必须先把模板的**真实结构**读出来，
后续 `render_docx.py`（填充）与 `validate.py`（格式/Word 域校验）都以它为准。

产出 `格式基线.md` 含两部分：
  1. 人读的中文摘要（页面、字体、一级标题清单、是否含目录）
  2. 一个 ```json 围栏块，供脚本消费（**唯一事实来源**）

用法：
    & $py scripts\\probe_template.py --template 实验报告模板.docx --out 格式基线.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

VERSION = "0.1"
HEADING_PREFIX = re.compile(r"^\s*(\d+)\s*[\.、．]\s*")
TOC_HINT = ("目录", "目 录")


class CannotExecute(Exception):
    pass


def norm_title(t: str) -> str:
    """标题归一化：去空白、去前导编号、去括号补充说明，便于草稿与模板对齐。"""
    s = re.sub(r"\s+", "", t or "")
    s = HEADING_PREFIX.sub("", s)
    s = re.sub(r"[（(].*?[)）]", "", s)
    return s


def probe(path: Path) -> dict:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise CannotExecute(
            "需要 python-docx；请按 references/运行环境适配.md §3.1 显式指定 runtime Python"
        ) from exc
    if not path.exists():
        raise CannotExecute(f"模板不存在：{path}")

    doc = docx.Document(str(path))
    paras = doc.paragraphs

    headings: list[dict] = []
    for i, p in enumerate(paras):
        st = p.style.name if p.style is not None else ""
        text = (p.text or "").strip()
        if not text:
            continue
        is_heading = st.lower().startswith("heading") or st.startswith("标题")
        if not is_heading:
            continue
        try:
            level = int(re.sub(r"\D", "", st) or 1)
        except ValueError:
            level = 1
        # 紧随其后的第一条非空、且不是标题的段落视为该章的「填写说明」
        hint = ""
        for j in range(i + 1, min(i + 4, len(paras))):
            t = (paras[j].text or "").strip()
            if not t:
                continue
            sj = paras[j].style.name if paras[j].style is not None else ""
            if sj.lower().startswith("heading") or sj.startswith("标题"):
                break
            hint = t
            break
        headings.append({
            "index": i,
            "level": level,
            "style": st,
            "text": text,
            "norm": norm_title(text),
            "hint": hint,
        })

    secs = []
    for s in doc.sections:
        secs.append({
            "page_w_mm": round(s.page_width.mm, 1),
            "page_h_mm": round(s.page_height.mm, 1),
            "left_mm": round(s.left_margin.mm, 1),
            "right_mm": round(s.right_margin.mm, 1),
            "top_mm": round(s.top_margin.mm, 1),
            "bottom_mm": round(s.bottom_margin.mm, 1),
        })

    fonts = {}
    for name in ("Normal", "Heading 1", "Heading 2", "Heading 3"):
        try:
            st = doc.styles[name]
        except KeyError:
            continue
        fonts[name] = {
            "font": st.font.name,
            "size_pt": st.font.size.pt if st.font.size else None,
        }

    body_xml = doc.element.body.xml
    has_toc_field = "instrText" in body_xml and "TOC" in body_xml
    has_toc_heading = any(
        any(h in (p.text or "") for h in TOC_HINT) for p in paras
    )
    # 前置信息行：标题行之后、第一个 Heading 之前的非空段落
    first_heading_idx = headings[0]["index"] if headings else len(paras)
    front = [
        (p.text or "").strip()
        for p in paras[:first_heading_idx]
        if (p.text or "").strip()
    ]

    return {
        "probe_version": VERSION,
        "template": path.name,
        "sections": secs,
        "fonts": fonts,
        "headings": headings,
        "front_matter": front,
        "tables": len(doc.tables),
        "has_toc_field": has_toc_field,
        "has_toc_heading": has_toc_heading,
        "toc_required": bool(has_toc_field or has_toc_heading),
        "body_anchor_found": any("{{正文}}" in (p.text or "") for p in paras),
    }


def to_markdown(r: dict) -> str:
    L: list[str] = []
    L.append("# 格式基线（由 probe_template.py 生成）")
    L.append("")
    L.append(f"- 模板：`{r['template']}`")
    L.append(f"- 探测脚本版本：{r['probe_version']}")
    L.append("")
    L.append("## 页面与字体")
    for i, s in enumerate(r["sections"]):
        L.append(
            f"- 节 {i}：{s['page_w_mm']}×{s['page_h_mm']} mm，"
            f"页边距 左{s['left_mm']} 右{s['right_mm']} 上{s['top_mm']} 下{s['bottom_mm']} mm"
        )
    for name, f in r["fonts"].items():
        L.append(f"- 样式 `{name}`：字体 {f['font'] or '（未显式设置）'}，字号 {f['size_pt'] or '（未显式设置）'} pt")
    L.append("")
    L.append("## 前置信息行（模板自带，不得删改）")
    for t in r["front_matter"]:
        L.append(f"- {t}")
    L.append("")
    L.append("## 一级/各级标题清单（**章节结构以本表为准**）")
    L.append("")
    L.append("| 序号 | 层级 | 样式 | 标题原文 | 归一化键 | 模板自带的填写说明 |")
    L.append("|---|---|---|---|---|---|")
    for h in r["headings"]:
        L.append(
            f"| {h['index']} | {h['level']} | `{h['style']}` | {h['text']} | `{h['norm']}` | {h['hint']} |"
        )
    L.append("")
    L.append("## 目录与锚点判定")
    L.append(f"- 模板含 TOC 域：{'是' if r['has_toc_field'] else '否'}")
    L.append(f"- 模板含「目录」标题：{'是' if r['has_toc_heading'] else '否'}")
    L.append(f"- **是否要求输出目录：{'是' if r['toc_required'] else '否'}**")
    L.append(f"- 模板含 `{{{{正文}}}}` 锚点：{'是' if r['body_anchor_found'] else '否'}")
    L.append("")
    if not r["toc_required"]:
        L.append(
            "> 模板没有目录。**不得自行插入目录**：那会改变课程模板结构，违反「模板是源文档」原则。"
        )
        L.append("> 此时 `validate.py` 的 Word 域项改为检查「未伪造目录」，页码仍需人工确认。")
        L.append("")
    L.append("## 机器可读基线（脚本唯一事实来源）")
    L.append("")
    L.append("```json")
    L.append(json.dumps(r, ensure_ascii=False, indent=2))
    L.append("```")
    L.append("")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="探测课程 docx 模板结构，产出格式基线")
    ap.add_argument("--template", required=True)
    ap.add_argument("--out", default="格式基线.md")
    ap.add_argument("--json", action="store_true", help="只把探测结果打到 stdout")
    args = ap.parse_args(argv)

    try:
        r = probe(Path(args.template))
    except CannotExecute as exc:
        print(f"无法执行：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0

    out = Path(args.out)
    out.write_text(to_markdown(r), encoding="utf-8")
    print(f"已写出：{out}")
    print(f"标题 {len(r['headings'])} 个；目录要求：{'是' if r['toc_required'] else '否'}；"
          f"正文锚点：{'有' if r['body_anchor_found'] else '无'}")
    if not r["headings"]:
        print("警告：模板里没有识别到任何 Heading 样式标题，章节结构无法对齐，请人工确认。")
        return 1
    if not r["body_anchor_found"]:
        print("提示：模板没有 {{正文}} 锚点，render_docx.py 必须用 --mode sections 按模板标题填充。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
