#!/usr/bin/env python3
"""阶段 7：复制课程 docx 模板后填充正文（**模板是源文档，不是风格参考**）。

两种填充模式：

1. `--mode sections`（**默认，适用于真实课程模板**）
   真实课程模板通常只有「一级标题 + 一句填写说明」，既没有 `{{正文}}` 锚点也没有目录。
   本模式按 `probe_template.py` 读出的**模板标题清单**逐章填充：标题原文取自模板、
   一字不改；模板自带的填写说明段落被草稿正文替换；草稿里的一级标题必须能对上模板，
   对不上即报错（新增顶级章节会破坏模板结构）。草稿的二级/三级标题自由使用。
   模板**没有**目录时**不插入目录**——伪造目录同样违反模板保真。

2. `--mode anchor`（T7 实测过的旧路径）
   模板含 `{{正文}}` 锚点与「目录」时使用，正文整体插入锚点之后，并做分节与页码重编。

两种模式都只写 Word 域、不算页码；脚本**不修改模板样式**。
本脚本**不验证**页码正确性与版式细节——那两项固定由人工更新域后目视确认。

用法：
    & $py scripts\\render_docx.py --template 实验报告模板.docx --draft 报告草稿.md \\
          --out 实验报告.docx --front 实验名称=系统辨识与模型验证
    & $py scripts\\render_docx.py --mode anchor --template 模板.docx --draft 报告草稿.md --out 实验报告.docx
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

VERSION = "0.2"
HEADING_STYLES = {
    1: ["Heading 1", "标题 1", "标题1"],
    2: ["Heading 2", "标题 2", "标题2"],
    3: ["Heading 3", "标题 3", "标题3"],
}
LIST_STYLES = ["List Paragraph", "列表段落"]
TABLE_STYLES = ["Table Grid", "网格型", "TableGrid"]

SECTPR_ORDER = [
    "w:headerReference", "w:footerReference", "w:footnotePr", "w:endnotePr", "w:type",
    "w:pgSz", "w:pgMar", "w:paperSrc", "w:pgBorders", "w:lnNumType", "w:pgNumType",
    "w:cols", "w:formProt", "w:vAlign", "w:noEndnote", "w:titlePg", "w:textDirection",
    "w:bidi", "w:rtlGutter", "w:docGrid", "w:printerSettings", "w:sectPrChange",
]


class CannotExecute(Exception):
    pass


def norm_title(t: str) -> str:
    s = re.sub(r"\s+", "", t or "")
    s = re.sub(r"^\s*\d+\s*[\.、．]\s*", "", s)
    s = re.sub(r"[（(].*?[)）]", "", s)
    return s


# ---------- 草稿解析 ----------


def parse_blocks(md: str):
    """把草稿解析成块序列。段落 ID 注释直接丢弃，不进 docx。"""
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line:
            continue
        if re.fullmatch(r"<!--\s*P\d+\s*-->", line):
            continue
        if line.startswith("<!--") and line.endswith("-->"):
            continue
        if line.startswith("```"):
            # Fenced code is literal text: never treat its # lines or list markers as Markdown.
            while i < len(lines) and not lines[i].strip().startswith("```"):
                yield ("code", lines[i])
                i += 1
            if i < len(lines):
                i += 1  # closing fence
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            yield ("heading", min(len(m.group(1)), 3), m.group(2).strip())
            continue
        m = re.match(r"^!\[(.*?)\]\((.*?)\)$", line)
        if m:
            yield ("image", m.group(1).strip(), m.group(2).strip())
            continue
        if line.startswith("|"):
            rows = []
            while i - 1 < len(lines) and lines[i - 1].strip().startswith("|"):
                cells = [c.strip() for c in lines[i - 1].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{1,}:?", c or "-") for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                yield ("table", rows)
            continue
        m = re.match(r"^[-*+]\s+(.*)$", line)
        if m:
            yield ("bullet", m.group(1).strip())
            continue
        m = re.match(r"^(\d+[.)、])\s+(.*)$", line)
        if m:
            # Preserve the visible step number; a generic List Paragraph style does not.
            yield ("para", f"{m.group(1)} {m.group(2).strip()}")
            continue
        yield ("para", line)


def group_sections(blocks):
    """按一级标题切分：[(level, title, [块...])]。level=0 表示正文前的前置块。"""
    groups: list[tuple[int, str, list]] = []
    cur: tuple[int, str, list] = (0, "", [])
    for b in blocks:
        if b[0] == "heading" and b[1] == 1:
            groups.append(cur)
            cur = (1, b[2], [])
        else:
            cur[2].append(b)
    groups.append(cur)
    return groups


def strip_inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    return text


BOLD_INLINE = re.compile(r"\*\*(.+?)\*\*")


def add_para_runs(p, text: str) -> None:
    """把 `**加粗**` 写成**加粗 run**，其余照常。

    草稿里的槽位标签（**判定** / **现象** / **证据** / **对比** / **归因** / **排除**）
    是读者的路标。原先一律 `strip_inline()` 把星号剥掉了事，标签和正文一样粗，
    六个槽位并排时读者分不出哪句是结论、哪句是引证。这里保留原文、只把加粗变成
    **run 级直接格式**（不是改模板样式定义）。纯文本内容与原先逐字一致。
    """
    pos = 0
    for m in BOLD_INLINE.finditer(text):
        plain = strip_inline(text[pos:m.start()])
        if plain:
            p.add_run(plain)
        p.add_run(strip_inline(m.group(1))).bold = True
        pos = m.end()
    tail = strip_inline(text[pos:])
    if tail:
        p.add_run(tail)


# ---------- docx 写入工具 ----------


def set_style(obj, candidates: list[str]) -> str | None:
    for name in candidates:
        try:
            obj.style = name
            return name
        except KeyError:
            continue
    return None


def insert_in_order(parent, el, tag: str):
    """按 sectPr 的 schema 顺序插入元素，避免 Word 报文档损坏。"""
    try:
        idx = SECTPR_ORDER.index(tag)
    except ValueError:
        parent.append(el)
        return
    for child in parent:
        ctag = "w:" + child.tag.split("}")[-1]
        if ctag in SECTPR_ORDER and SECTPR_ORDER.index(ctag) > idx:
            child.addprevious(el)
            return
    parent.append(el)


def add_toc_field(paragraph):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = r'TOC \o "1-3" \h \z \u'
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, sep, end):
        run._r.append(el)


def has_toc_field(doc) -> bool:
    xml = doc.element.body.xml
    return "instrText" in xml and "TOC" in xml


def strip_page_fields(footer) -> int:
    removed = 0
    for p in list(footer.paragraphs):
        xml = p._p.xml
        if "instrText" in xml and "PAGE" in xml:
            p._p.getparent().remove(p._p)
            removed += 1
    return removed


def make_body_footer_part(doc):
    """给正文节造一个独立 footer part（居中 PAGE 域），避免与前置节共用同一个 part。"""
    from docx.opc.constants import CONTENT_TYPE as CT
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.parts.hdrftr import FooterPart
    from docx.text.paragraph import Paragraph

    xml = f'<w:ftr {nsdecls("w")}><w:p><w:pPr><w:jc w:val="center"/></w:pPr></w:p></w:ftr>'
    part = FooterPart(
        PackURI("/word/footer_body.xml"), CT.WML_FOOTER, parse_xml(xml), doc.part.package
    )
    rId = doc.part.relate_to(part, RT.FOOTER)
    para = Paragraph(part.element.find(qn("w:p")), part)
    add_field_page(para)
    return rId


def add_field_page(paragraph):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, end):
        run._r.append(el)


def add_table_borders(table, doc=None, sz: int = 8):
    """给输出表格加可见边框，并按内容自适应列宽。

    课程模板常常没有表格样式（`TABLE_STYLES` 回退成普通表格），出来的表**一条边框都没有**，
    读者根本分不清行列。这里加的是**直接格式**（w:tblBorders / w:tblW / w:tblLayout），
    不碰模板的样式定义，也不改模板文件本身。

    宽度按版心精确算：Word 把单元格边距算在边框**外侧**，所以要让边框与版心齐平，
    表格内容宽度要减掉左右两个单元格边距，缩进则补上一个左边距。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tblPr = table._tbl.tblPr
    cell_side = 108  # 左右单元格边距（twips）

    def ensure(tag: str, successors: tuple[str, ...]):
        el = tblPr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            tblPr.insert_element_before(el, *successors)
        return el

    # 版心宽度（twips）：页面宽 − 左右页边距
    text_tw = 9404  # 兜底值（Letter + 2.5cm 页边距）
    if doc is not None and doc.sections:
        sec = doc.sections[0]
        try:
            text_tw = int((sec.page_width - sec.left_margin - sec.right_margin) / 635)
        except Exception:
            pass

    # 单元格边距：显式写死，左右一致
    cell_mar = ensure("w:tblCellMar", ("w:tblLook",))
    for side, w in (("top", 0), ("left", cell_side), ("bottom", 0), ("right", cell_side)):
        el = cell_mar.find(qn(f"w:{side}"))
        if el is None:
            el = OxmlElement(f"w:{side}")
            cell_mar.append(el)
        el.set(qn("w:w"), str(w))
        el.set(qn("w:type"), "dxa")

    # 边框外沿宽度 = 表格宽度（dxa）；左边沿 = 版心左沿（靠 tblInd 抵消单元格左边距）
    w = ensure("w:tblW", ("w:jc", "w:tblCellSpacing", "w:tblInd", "w:tblBorders", "w:shd",
                           "w:tblLayout", "w:tblCellMar", "w:tblLook"))
    w.set(qn("w:w"), str(max(text_tw, 1000)))
    w.set(qn("w:type"), "dxa")

    # 缩进补上一个左边距：边框左沿 = 版心左沿
    ind = ensure("w:tblInd", ("w:tblBorders", "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"))
    ind.set(qn("w:w"), str(cell_side))
    ind.set(qn("w:type"), "dxa")

    # 列宽按内容自适应
    layout = ensure("w:tblLayout", ("w:tblCellMar", "w:tblLook"))
    layout.set(qn("w:type"), "autofit")

    borders = ensure("w:tblBorders", ("w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"))
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = borders.find(qn(f"w:{edge}"))
        if el is None:
            el = OxmlElement(f"w:{edge}")
            borders.append(el)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "000000")

    table.autofit = True


def build_elements(doc, blocks, draft_dir: Path, image_width_cm: float, warnings: list[str], style_misses: set[str], table_borders: bool = True):
    """把块序列写成 docx 元素列表（不插入文档）。"""
    from docx.shared import Cm

    created: list = []
    for block in blocks:
        kind = block[0]
        if kind == "heading":
            _, level, text = block
            p = doc.add_paragraph()
            if set_style(p, HEADING_STYLES[level]) is None:
                style_misses.add(f"标题 {level}")
                p.add_run(text).bold = True
            else:
                p.add_run(text)
            created.append(p._p)
        elif kind == "para":
            p = doc.add_paragraph()
            add_para_runs(p, block[1])
            created.append(p._p)
        elif kind == "code":
            p = doc.add_paragraph()
            p.add_run(block[1])
            created.append(p._p)
        elif kind in ("bullet", "number"):
            p = doc.add_paragraph()
            if set_style(p, LIST_STYLES) is None:
                style_misses.add("列表")
                p.add_run("・" + strip_inline(block[1]))
            else:
                p.add_run(strip_inline(block[1]))
            created.append(p._p)
        elif kind == "image":
            _, alt, path = block
            img = Path(path)
            if not img.is_absolute():
                img = (draft_dir / img).resolve()
            if not img.exists():
                warnings.append(f"图片不存在，已跳过：{path}")
                continue
            p = doc.add_paragraph()
            p.add_run().add_picture(str(img), width=Cm(image_width_cm))
            # 图与图注不要被分页拆散
            p.paragraph_format.keep_with_next = True
            created.append(p._p)
            if alt:
                created.append(doc.add_paragraph(alt)._p)
        elif kind == "table":
            rows = block[1]
            table = doc.add_table(rows=len(rows), cols=max(len(r) for r in rows))
            if set_style(table, TABLE_STYLES) is None:
                style_misses.add("表格")
            for ri, row in enumerate(rows):
                for ci, cell in enumerate(row):
                    if ci < len(table.columns):
                        table.cell(ri, ci).text = strip_inline(cell)
            if table_borders:
                add_table_borders(table, doc)
                for cell in table.rows[0].cells:
                    for para in cell.paragraphs:
                        for run in para.runs:
                            run.bold = True
            created.append(table._element)
    return created


def detach(elements: list) -> None:
    for el in elements:
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def _all_paragraphs(doc):
    """Body paragraphs plus paragraphs inside (possibly nested) tables."""
    out = list(doc.paragraphs)

    def walk_tables(tables):
        for table in tables:
            for row in table.rows:
                for cell in row.cells:
                    out.extend(cell.paragraphs)
                    walk_tables(cell.tables)

    walk_tables(doc.tables)
    return out


def _replace_in_paragraph(p, pattern, value: str) -> bool:
    """Replace the first match in-place without destroying unrelated run styles."""
    runs = p.runs
    if not runs:
        return False
    text = "".join(r.text or "" for r in runs)
    m = pattern.search(text)
    if not m:
        return False
    start, end = m.span()
    spans = []
    pos = 0
    for r in runs:
        n = len(r.text or "")
        spans.append((pos, pos + n))
        pos += n
    si = next((i for i, (a, b) in enumerate(spans) if a <= start < b), None)
    ei = next((i for i, (a, b) in enumerate(spans) if a < end <= b), None)
    if si is None or ei is None:
        return False
    new_text = f"{m.group(1)}{value}　"
    if si == ei:
        old = runs[si].text or ""
        so = start - spans[si][0]
        eo = end - spans[si][0]
        runs[si].text = old[:so] + new_text + old[eo:]
    else:
        old = runs[si].text or ""
        runs[si].text = old[:start - spans[si][0]] + new_text
        for j in range(si + 1, ei):
            runs[j].text = ""
        runs[ei].text = (runs[ei].text or "")[end - spans[ei][0]:]
    return True


def apply_front_fills(doc, front: dict[str, str], warnings: list[str]) -> list[str]:
    """把 `key=value` 填进模板前置信息行里对应的下划线空位（含表格）。"""
    done: list[str] = []
    done_keys: set[str] = set()
    paragraphs = _all_paragraphs(doc)
    for p in paragraphs:
        text = p.text or ""
        if not text.strip():
            continue
        for key, val in front.items():
            if key not in text:
                continue
            pat = re.compile(rf"({re.escape(key)}\s*)[_＿]{{2,}}")
            if _replace_in_paragraph(p, pat, val):
                done.append(f"{key}={val}")
                done_keys.add(key)
    missing = [k for k in front if k not in done_keys]
    if missing:
        warnings.append("前置信息行里没找到可填的空位：" + "、".join(missing))
    return done


# ---------- 模式一：按模板章节填充 ----------


def render_sections(template: Path, draft: Path, out: Path, args) -> dict:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise CannotExecute(
            "需要 python-docx；请按 references/运行环境适配.md §3.1 显式指定 runtime Python"
        ) from exc
    import probe_template

    if not template.exists():
        raise CannotExecute(f"模板不存在：{template}")
    if not draft.exists():
        raise CannotExecute(f"草稿不存在：{draft}")
    if out.resolve() == template.resolve():
        raise CannotExecute("--out 不能覆盖模板")

    base = probe_template.probe(template)
    shutil.copy(template, out)
    doc = docx.Document(str(out))
    report: dict = {
        "mode": "sections",
        "template": str(template),
        "out": str(out),
        "warnings": [],
        "filled": [],
        "unfilled": [],
    }

    front = {}
    for item in args.front or []:
        if "=" not in item:
            raise CannotExecute(f"--front 需要 key=value 形式，收到：{item}")
        k, v = item.split("=", 1)
        front[k.strip()] = v.strip()
    if front:
        report["front_filled"] = apply_front_fills(doc, front, report["warnings"])

    blocks = list(parse_blocks(draft.read_text(encoding="utf-8")))
    groups = group_sections(blocks)
    report["blocks"] = len(blocks)

    by_norm: dict[str, tuple[int, str, list]] = {}
    preamble: list = []
    for lvl, title, blks in groups:
        if lvl == 0:
            preamble = blks
            continue
        key = norm_title(title)
        if key in by_norm:
            raise CannotExecute(f"草稿里一级标题重复：{title}")
        by_norm[key] = (lvl, title, blks)

    tpl_heads = base["headings"]
    tpl_norms = {norm_title(h["text"]) for h in tpl_heads}

    # 草稿里对不上模板的一级标题 = 破坏模板结构，直接报错
    extra = [t for _, t, _ in by_norm.values() if norm_title(t) not in tpl_norms]
    if extra:
        raise CannotExecute(
            "草稿里这些一级标题在课程模板中不存在，会新增顶级章节："
            + "、".join(extra)
            + "。请改为模板既有章节，或降级为二级/三级标题。"
        )
    if preamble:
        report["warnings"].append(
            f"草稿在第一个一级标题之前有 {len(preamble)} 个块，已忽略（前置信息行以模板为准）"
        )

    paras = doc.paragraphs
    style_misses: set[str] = set()

    # 从后往前处理，避免下标因删除而失效
    for hi in range(len(tpl_heads) - 1, -1, -1):
        h = tpl_heads[hi]
        start = h["index"] + 1
        end = tpl_heads[hi + 1]["index"] if hi + 1 < len(tpl_heads) else len(paras)
        key = norm_title(h["text"])
        hit = by_norm.get(key)

        if hit is None:
            report["unfilled"].append(h["text"])
            continue

        # 删除模板自带的填写说明（非空段落），保留空段落维持间距
        for j in range(end - 1, start - 1, -1):
            if j < len(paras) and (paras[j].text or "").strip():
                paras[j]._p.getparent().remove(paras[j]._p)

        elems = build_elements(doc, hit[2], draft.parent, args.image_width_cm, report["warnings"], style_misses, not args.no_table_borders)
        detach(elems)
        anchor = doc.paragraphs[h["index"]]._p if h["index"] < len(doc.paragraphs) else None
        if anchor is None:
            raise CannotExecute(f"模板标题下标失效：{h['text']}")
        ref = anchor
        for el in elems:
            ref.addnext(el)
            ref = el
        report["filled"].append(h["text"])

    if style_misses:
        report["warnings"].append(
            "模板缺少样式：" + "、".join(sorted(style_misses)) + "；已退回普通段落/加粗，请目视检查"
        )

    # 目录：模板要求才写；模板没有目录就**不伪造**
    if base["toc_required"]:
        if has_toc_field(doc):
            report["toc"] = "模板已有 TOC 域，未改动"
        else:
            anchor = next((p for p in doc.paragraphs if "目录" in (p.text or "")), None)
            if anchor is None:
                report["warnings"].append("基线判定需要目录，但模板里找不到「目录」段落，未插入 TOC 域")
                report["toc"] = "未插入"
            else:
                from docx.oxml import OxmlElement
                from docx.text.paragraph import Paragraph

                new_p = OxmlElement("w:p")
                anchor._p.addnext(new_p)
                add_toc_field(Paragraph(new_p, anchor._parent))
                report["toc"] = "已在「目录」之后插入 TOC 域"
    else:
        report["toc"] = "模板无目录，按模板保真不插入"
        if has_toc_field(doc):
            report["warnings"].append("模板本无目录，输出里却出现了 TOC 域，请确认不是脚本伪造")

    report["page_restart"] = "sections 模式不做分节与页码重编（模板为单节、无前置页码）"
    doc.save(str(out))
    return report


# ---------- 模式二：锚点式填充（T7 旧路径） ----------


def render_anchor(template: Path, draft: Path, out: Path, args) -> dict:
    try:
        import docx
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
    except ImportError as exc:  # pragma: no cover
        raise CannotExecute(
            "需要 python-docx；请按 references/运行环境适配.md §3.1 显式指定 runtime Python"
        ) from exc

    if not template.exists():
        raise CannotExecute(f"模板不存在：{template}")
    if not draft.exists():
        raise CannotExecute(f"草稿不存在：{draft}")
    if out.resolve() == template.resolve():
        raise CannotExecute("--out 不能覆盖模板")

    shutil.copy(template, out)
    doc = docx.Document(str(out))
    report: dict = {"mode": "anchor", "template": str(template), "out": str(out), "warnings": []}

    if has_toc_field(doc):
        report["toc"] = "模板已有 TOC 域，未改动"
    else:
        anchor = next((p for p in doc.paragraphs if args.toc_anchor in p.text), None)
        if anchor is None:
            raise CannotExecute(
                f"模板里既没有 TOC 域，也找不到含「{args.toc_anchor}」的段落；"
                "请在模板目录处加一行，或用 --toc-anchor 指定锚点文字"
            )
        from docx.text.paragraph import Paragraph

        new_p = OxmlElement("w:p")
        anchor._p.addnext(new_p)
        add_toc_field(Paragraph(new_p, anchor._parent))
        report["toc"] = f"已在「{args.toc_anchor}」之后插入 TOC 域"

    anchor_para = next((p for p in doc.paragraphs if args.body_anchor in p.text), None)
    if anchor_para is None:
        report["warnings"].append(
            f"模板里没有「{args.body_anchor}」锚点，正文已追加到文档末尾；"
            "若封面/目录之后还有内容，请检查顺序"
        )

    style_misses: set[str] = set()
    blocks = list(parse_blocks(draft.read_text(encoding="utf-8")))
    report["blocks"] = len(blocks)
    created = build_elements(doc, blocks, draft.parent, args.image_width_cm, report["warnings"], style_misses, not args.no_table_borders)
    detach(created)

    if anchor_para is not None and created:
        ref = anchor_para._p
        for el in created:
            ref.addnext(el)
            ref = el
        if args.keep_anchor:
            report["body_anchor"] = f"保留锚点段落「{anchor_para.text}」"
        else:
            anchor_para._p.getparent().remove(anchor_para._p)
            report["body_anchor"] = "锚点段落已删除"

    if style_misses:
        report["warnings"].append(
            "模板缺少样式：" + "、".join(sorted(style_misses)) + "；已退回普通段落/加粗，请目视检查"
        )

    if args.no_page_restart:
        report["page_restart"] = "已按 --no-page-restart 跳过"
    elif anchor_para is None:
        report["page_restart"] = "未找到正文锚点，跳过分节（封面/目录页码需人工处理）"
        report["warnings"].append("未做分节：封面与目录可能仍被计入正文页码")
    else:
        body = doc.element.body
        last_sect = body.find(qn("w:sectPr"))
        if last_sect is None:
            report["page_restart"] = "模板没有 sectPr，跳过"
        else:
            front = copy.deepcopy(last_sect)
            prev_para = created[0].getprevious() if created else None
            if prev_para is None or prev_para.tag != qn("w:p"):
                report["page_restart"] = "正文前一个元素不是段落，跳过分节"
                report["warnings"].append("未做分节：封面与目录可能仍被计入正文页码")
            else:
                pPr = prev_para.get_or_add_pPr()
                old = pPr.find(qn("w:sectPr"))
                if old is not None:
                    pPr.remove(old)
                pPr.append(front)
                pg = last_sect.find(qn("w:pgNumType"))
                if pg is None:
                    pg = OxmlElement("w:pgNumType")
                    insert_in_order(last_sect, pg, "w:pgNumType")
                pg.set(qn("w:start"), "1")
                body_rId = make_body_footer_part(doc)
                for ref in last_sect.findall(qn("w:footerReference")):
                    last_sect.remove(ref)
                new_ref = OxmlElement("w:footerReference")
                new_ref.set(qn("w:type"), "default")
                new_ref.set(qn("r:id"), body_rId)
                insert_in_order(last_sect, new_ref, "w:footerReference")
                removed = 0
                for sec in doc.sections[:-1]:
                    sec.footer.is_linked_to_previous = False
                    removed += strip_page_fields(sec.footer)
                report["page_restart"] = (
                    f"已分节；正文页码从 1 重新编号；前置节移除 PAGE 域 {removed} 处；"
                    "正文节页脚使用独立 footer part 并写入 PAGE 域"
                )

    doc.save(str(out))
    return report


# ---------- 自检 ----------


def selfcheck(out: Path, draft: Path, report: dict) -> list[str]:
    import docx

    problems: list[str] = []
    d = docx.Document(str(out))
    text = "\n".join(p.text for p in d.paragraphs)
    if "<!--P" in text:
        problems.append("段落 ID 注释泄漏进 docx")
    if report["mode"] == "sections":
        if report.get("unfilled"):
            problems.append("模板章节未填充：" + "、".join(report["unfilled"]))
        for t in report.get("filled", []):
            if norm_title(t) and norm_title(t) not in norm_title(text):
                problems.append(f"输出里找不到模板标题：{t}")
        if not report.get("toc", "").startswith("模板无目录") and not has_toc_field(d):
            problems.append("基线要求目录，但输出里没有 TOC 域")
    else:
        if not has_toc_field(d):
            problems.append("输出里没有 TOC 域")
        heads = [b[2] for b in parse_blocks(draft.read_text(encoding="utf-8")) if b[0] == "heading"]
        for h in heads[:3]:
            if h and h not in text:
                problems.append(f"正文缺少标题：{h}")
        if "已分节" in str(report.get("page_restart", "")) and len(d.sections) < 2:
            problems.append("没有生成第二节，页码重编可能未生效")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="复制课程模板并填充正文（模板是源文档）")
    ap.add_argument("--template", required=True)
    ap.add_argument("--draft", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["sections", "anchor"], default="sections")
    ap.add_argument("--front", action="append", default=[], help="填充模板前置信息行，key=value，可重复")
    ap.add_argument("--toc-anchor", default="目录")
    ap.add_argument("--body-anchor", default="{{正文}}")
    ap.add_argument("--keep-anchor", action="store_true", help="保留正文锚点段落")
    ap.add_argument("--no-page-restart", action="store_true", help="不做分节与页码重编")
    ap.add_argument("--image-width-cm", type=float, default=11.0, help="图片宽度（cm）。默认 11.0：截图块高约 6.2 cm，连图注一起不至于把整页推走留下大块空白")
    ap.add_argument("--no-table-borders", action="store_true", help="不给输出表格加直接边框（模板自带表格样式时可用）")
    args = ap.parse_args(argv)

    template, draft, out = Path(args.template), Path(args.draft), Path(args.out)
    try:
        report = (
            render_sections(template, draft, out, args)
            if args.mode == "sections"
            else render_anchor(template, draft, out, args)
        )
    except CannotExecute as exc:
        print(f"无法执行：{exc}", file=sys.stderr)
        return 2

    problems = selfcheck(out, draft, report)

    print(f"模式：{report['mode']}")
    print(f"模板：{report['template']}")
    print(f"输出：{report['out']}")
    print(f"TOC：{report.get('toc')}")
    print(f"正文块数：{report.get('blocks')}")
    if report["mode"] == "sections":
        print(f"已填充章节：{'、'.join(report.get('filled', [])) or '（无）'}")
        if report.get("front_filled"):
            print(f"前置信息已填：{'、'.join(report['front_filled'])}")
    print(f"页码：{report.get('page_restart')}")
    for w in report["warnings"]:
        print(f"警告：{w}")
    if problems:
        print("自检未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("自检通过：模板标题原样保留、正文已写入、段落 ID 未泄漏。")
    print()
    print("交付说明必须写给同学：")
    print("  1. 模板前置信息行（学院/专业/班级/姓名/实验日期/指导老师）需由本人填写。")
    print("  2. 若输出含目录域：打开 docx 后按 Ctrl+A 全选，再按 F9 更新域，页码才会正确。")
    print("本脚本不验证页码正确性与版式细节——这两项由人工更新域后目视确认。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
