#!/usr/bin/env python3
"""确定性校验，输出 PASS / NEEDS_FIXES / UNVERIFIED 三态（简报 6.7）。

铁律：**缺失证据或无法执行的必查项一律计为 UNVERIFIED，不得计为 PASS。**

本脚本只做**形式与结构**校验，不判断物理正确性。人工判据（格式、独立审查、逻辑闭环、
可追溯、Word 域页码）以 `审查记录.md` 里的确认项为证据——脚本只检查记录是否存在，
**不为记录的真实性背书**。

退出码：0 PASS / 1 NEEDS_FIXES / 2 UNVERIFIED / 3 用法或读取错误
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import compare_similarity as sim  # noqa: E402

PASS, FIX, UNV = "PASS", "NEEDS_FIXES", "UNVERIFIED"
SEVERITY = {PASS: 0, UNV: 1, FIX: 2}

NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")
PLACEHOLDER = re.compile(r"TBD|待补|xxx|XXX|？？？|\?\?\?|TODO")
FIGREF = re.compile(r"([图表])\s*(\d+)")
EVIDENCE = re.compile(r"图\s*\d+|表\s*\d+|\bM\d{2}\b|实测|理论|数据")
SUBJECTIVE = ("写得好", "分析到位", "写得清楚", "内容丰富", "逻辑清晰", "表达流畅", "分析深刻")
CONFIRM_KEYS = ("格式", "独立审查", "逻辑闭环", "可追溯", "Word 域")


class Check:
    def __init__(self, name: str, status: str, details: list[str] | None = None, evidence: str = ""):
        self.name = name
        self.status = status
        self.details = details or []
        self.evidence = evidence

    def to_dict(self) -> dict:
        return {
            "check": self.name,
            "status": self.status,
            "evidence": self.evidence,
            "details": self.details,
        }


# ---------- 解析工具 ----------


def read_optional(path: str | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    return p.read_text(encoding="utf-8", errors="replace")


def split_items(text: str) -> list[tuple[str | None, int, str]]:
    """返回 [(段落ID, 行号, 行内容)]，跳过段落 ID 注释行与代码块内容。"""
    items: list[tuple[str | None, int, str]] = []
    cur: str | None = None
    in_fence = False
    for i, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"\s*<!--\s*(P\d+)\s*-->\s*$", line)
        if m:
            cur = m.group(1)
            continue
        items.append((cur, i, line))
    return items


def sections(text: str) -> list[tuple[int, str, int, int]]:
    """Return (level, title, start_line, end_line) with subtree-inclusive ranges.

    A section runs until the next heading of the same or a higher level. This keeps
    a ``###`` sub-heading inside its enclosing ``##`` section for checks such as
    placeholder scope and conclusion coverage.
    """
    lines = text.splitlines()
    heads: list[tuple[int, str, int]] = []
    for i, line in enumerate(lines, 1):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            heads.append((len(m.group(1)), m.group(2).strip(), i))
    out = []
    for idx, (lvl, title, start) in enumerate(heads):
        end = len(lines)
        for later_lvl, _later_title, later_start in heads[idx + 1 :]:
            if later_lvl <= lvl:
                end = later_start - 1
                break
        out.append((lvl, title, start, end))
    return out


def parse_tables(text: str) -> dict[str, list[list[str]]]:
    """按所在标题收集 markdown 表格：{标题: [行...]}，行已去掉分隔行。"""
    out: dict[str, list[list[str]]] = {}
    cur: str | None = None
    buf: list[str] = []

    def flush() -> None:
        nonlocal buf
        if cur and buf:
            rows = []
            for line in buf:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if all(re.fullmatch(r":?-{1,}:?", c or "-") for c in cells):
                    continue
                rows.append(cells)
            if rows:
                out.setdefault(cur, []).extend(rows)
        buf = []

    for line in text.splitlines():
        h = re.match(r"^(#{1,6})\s+(.*)$", line)
        if h:
            flush()
            cur = h.group(2).strip()
            continue
        if line.strip().startswith("|"):
            buf.append(line)
        else:
            flush()
    flush()
    return out


def parse_block_under(text: str, heading_keyword: str) -> list[str]:
    """取某标题下的第一个围栏代码块，一行一项。"""
    m = re.search(rf"^#{{1,6}}\s+.*{heading_keyword}.*$", text, flags=re.M)
    if not m:
        return []
    rest = text[m.end() :]
    b = re.search(r"```[^\n]*\n(.*?)```", rest, flags=re.S)
    if not b:
        return []
    return [line.strip() for line in b.group(1).splitlines() if line.strip()]


def col_index(header: list[str], *names: str) -> int | None:
    for i, h in enumerate(header):
        for n in names:
            if n in h:
                return i
    return None


def clean_for_numbers(line: str) -> str:
    s = line
    s = re.sub(r"^\s*#{1,6}\s*\d+(?:\.\d+)*\s*", "", s)  # 标题编号
    s = re.sub(r"^\s*\d+[.)、]\s*", "", s)  # 有序列表
    s = re.sub(r"^\s*[-*+]\s*", "", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"§\s*\d+(?:\.\d+)*", "", s)
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "", s)
    s = re.sub(r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", "", s)
    s = re.sub(r"\[\s*\d+\s*\]", "", s)  # 参考文献序号
    s = re.sub(r"\b[A-Z]{1,2}\d{1,3}\b", "", s)  # 指标/评分点 ID
    s = re.sub(r"式\s*\(?\s*\d+(?:[-—]\d+)?\s*\)?", "", s)
    s = FIGREF.sub("", s)  # 图/表编号已单独收集
    return s


def numbers_in(items: list[tuple[str | None, int, str]]) -> list[tuple[str | None, int, str, str]]:
    out = []
    for pid, lineno, line in items:
        for tok in NUM.findall(clean_for_numbers(line)):
            out.append((pid, lineno, tok, line.strip()[:60]))
    return out


def parse_confirmations(review_text: str | None) -> dict[str, str]:
    """从审查记录里取人工确认项：`- 格式：已目视确认…`"""
    out: dict[str, str] = {}
    if not review_text:
        return out
    for line in review_text.splitlines():
        m = re.match(r"^\s*[-*]\s*(.+?)\s*[：:]\s*(.+)$", line)
        if not m:
            continue
        key, value = m.group(1).strip(), m.group(2).strip()
        for k in CONFIRM_KEYS:
            if k in key and value and not re.search(r"未确认|待确认|否|未定", value):
                out[k] = value
    return out


# ---------- 各项校验 ----------


def check_facts(items, card_text: str | None) -> Check:
    name = "事实一致（正文数字 = 指标卡片/白名单）"
    if card_text is None:
        return Check(name, UNV, ["未提供指标卡片，无法核对正文数字"], "缺 指标卡片")
    tables = parse_tables(card_text)
    allowed: set[str] = set()

    def add(cell: str) -> None:
        for t in NUM.findall(cell or ""):
            allowed.add(t.lstrip("+"))

    for title, rows in tables.items():
        if not rows:
            continue
        header, data = rows[0], rows[1:]
        if "指标表" in title:
            i = col_index(header, "数值")
        elif "理论值" in title:
            i = col_index(header, "理论值")
        elif "工况条件" in title:
            i = col_index(header, "值")
        elif "冲突登记" in title:
            for nm in ("实测", "理论", "偏差"):
                j = col_index(header, nm)
                if j is not None:
                    for r in data:
                        add(r[j] if j < len(r) else "")
            continue
        elif "推算" in title or "假设" in title:
            for r in data:
                for c in r:
                    add(c)
            continue
        else:
            continue
        if i is not None:
            for r in data:
                add(r[i] if i < len(r) else "")

    for tok in parse_block_under(card_text, "白名单"):
        for t in NUM.findall(tok):
            allowed.add(t.lstrip("+"))

    bad = [
        f"{pid or '（无段落ID）'}:L{ln} 数字 {tok}  ← {ctx}"
        for pid, ln, tok, ctx in numbers_in(items)
        if tok.lstrip("+") not in allowed
    ]
    if bad:
        return Check(
            name,
            FIX,
            bad[:40] + ([f"…共 {len(bad)} 处"] if len(bad) > 40 else []),
            "正文数字无法回溯到指标卡片或白名单；补进卡片或白名单，或删掉该数字",
        )
    return Check(name, PASS, [], f"可回溯数字集合 {len(allowed)} 个")


def check_figures(draft_text: str, card_text: str | None) -> Check:
    name = "图表闭合"
    if card_text is None:
        return Check(name, UNV, ["未提供指标卡片，无法核对图表清单"], "缺 指标卡片")
    refs = {f"{a}{b}" for a, b in FIGREF.findall(draft_text)}
    defined: set[str] = set()
    for title, rows in parse_tables(card_text).items():
        if "图表清单" not in title or not rows:
            continue
        i = col_index(rows[0], "图ID", "编号")
        if i is None:
            continue
        for r in rows[1:]:
            cell = r[i] if i < len(r) else ""
            for a, b in FIGREF.findall(cell):
                defined.add(f"{a}{b}")
    problems = []
    for ref in sorted(refs - defined):
        problems.append(f"正文引用了 {ref}，但图表清单里没有")
    for ref in sorted(defined - refs):
        problems.append(f"图表清单有 {ref}，但正文从未引用")
    if problems:
        return Check(name, FIX, problems, f"引用 {len(refs)} 个 / 清单 {len(defined)} 个")
    return Check(name, PASS, [], f"引用 {len(refs)} 个，与清单一致")


def check_placeholders(draft_text: str) -> Check:
    name = "无占位符（【待补】只在存疑层）"
    secs = sections(draft_text)
    doubt = next(((s, e) for _, t, s, e in secs if "存疑" in t), None)
    lines = draft_text.splitlines()
    bad = []
    for i, line in enumerate(lines, 1):
        if not PLACEHOLDER.search(line):
            continue
        if doubt and doubt[0] <= i <= doubt[1]:
            continue
        bad.append(f"L{i} ← {line.strip()[:60]}")
    if bad:
        return Check(name, FIX, bad, "占位符必须移入 ## 存疑层，并写明需补什么")
    if not doubt and PLACEHOLDER.search(draft_text):
        return Check(name, FIX, ["草稿没有 ## 存疑层 章节，【待补】无处承接"], "")
    return Check(name, PASS, [], "存疑层外的占位符为零")


def check_banned(items, words_path: str) -> Check:
    name = "无空话（禁用词零命中）"
    text = read_optional(words_path)
    if text is None:
        return Check(name, UNV, [f"读不到禁用词表：{words_path}"], "缺 禁用词表")
    words = parse_block_under(text, "词表")
    if not words:
        return Check(name, UNV, ["禁用词表里没有可解析的代码块"], "词表解析失败")
    hits = []
    for pid, ln, line in items:
        for w in words:
            if w and w in line:
                hits.append(f"{pid or '（无段落ID）'}:L{ln} 命中「{w}」 ← {line.strip()[:50]}")
    if hits:
        return Check(name, FIX, hits, f"词表 {len(words)} 条")
    return Check(name, PASS, [], f"词表 {len(words)} 条零命中")


def check_rubric(rubric_text: str | None, draft_text: str) -> Check:
    name = "评分点覆盖"
    if rubric_text is None:
        return Check(name, UNV, ["未提供评分点清单"], "缺 评分点清单")
    tables = parse_tables(rubric_text)
    rows = None
    for title, t in tables.items():
        if t and any("评分点" in h for h in t[0]):
            rows = t
            break
    if not rows:
        return Check(name, UNV, ["评分点清单里没有可解析的表格"], "解析失败")
    header, data = rows[0], rows[1:]
    i_no = col_index(header, "编号")
    i_point = col_index(header, "评分点")
    i_judge = col_index(header, "判定方式")
    i_cover = col_index(header, "覆盖位置")
    i_evid = col_index(header, "证据")
    i_state = col_index(header, "状态")
    draft_ids = set(re.findall(r"<!--\s*(P\d+)\s*-->", draft_text))
    problems = []
    if len(data) < 10:
        problems.append(f"评分点只有 {len(data)} 条，不足 10 条可判定特征")
    for r in data:
        def cell(i):
            return r[i].strip() if i is not None and i < len(r) else ""

        no = cell(i_no) or "?"
        state = cell(i_state)
        cover = cell(i_cover)
        if any(s in cell(i_judge) or s in cell(i_point) for s in SUBJECTIVE):
            problems.append(f"{no} 判定方式不可判定（含主观描述）")
        if state and state not in ("已覆盖", "不适用"):
            problems.append(f"{no} 状态为「{state}」，应为 已覆盖 或 不适用")
        if state == "不适用":
            if not cell(i_evid) or cell(i_evid) == "—":
                problems.append(f"{no} 标为不适用但没有写理由")
            continue
        if not cover or cover == "—":
            problems.append(f"{no} 没有填覆盖位置")
            continue
        for pid in re.findall(r"P\d+", cover):
            if pid not in draft_ids:
                problems.append(f"{no} 覆盖位置指向 {pid}，但草稿里没有这个段落 ID")
    if problems:
        return Check(name, FIX, problems, f"共 {len(data)} 条评分点")
    return Check(name, PASS, [], f"共 {len(data)} 条评分点全部覆盖")


def check_logic(draft_text: str, confirms: dict[str, str]) -> Check:
    name = "逻辑闭环（结论可回指证据链）"
    secs = sections(draft_text)
    sec = next(((s, e, t) for _, t, s, e in secs if "结论" in t or "总结" in t), None)
    if not sec:
        return Check(name, FIX, ["草稿没有结论章（模板若用「总结」也算）"], "")
    s, e, _ = sec
    # 存疑层/待补事项是显式承认未知，不参与「结论必须回指证据」的判定
    doubt_ranges = [(ds, de) for _, t, ds, de in secs if "存疑" in t or "待补" in t]
    lines = draft_text.splitlines()
    para: dict[str | None, list[str]] = {}
    order: list[str | None] = []
    cur = None
    for i in range(s, e + 1):
        if any(ds <= i <= de for ds, de in doubt_ranges):
            continue
        line = lines[i - 1]
        m = re.match(r"\s*<!--\s*(P\d+)\s*-->\s*$", line)
        if m:
            cur = m.group(1)
            continue
        if not line.strip() or line.strip().startswith("|") or line.strip().startswith("#"):
            continue
        if cur not in para:
            para[cur] = []
            order.append(cur)
        para[cur].append(line)
    bad = []
    for pid in order:
        body = "".join(para[pid])
        if not EVIDENCE.search(body):
            bad.append(f"{pid or '（无段落ID）'} 结论句没有引用图/表/指标/实测数据")
    if bad:
        return Check(name, FIX, bad, "每条结论必须能回指证据")
    if "逻辑闭环" in confirms:
        return Check(name, PASS, [], f"结构齐备 + 审查记录确认：{confirms['逻辑闭环']}")
    return Check(
        name,
        UNV,
        ["结论结构齐备，但推理是否成立脚本判断不了，需审查者在 审查记录.md 确认"],
        "缺 审查记录 的「逻辑闭环」确认项",
    )


UNIT_NUM = re.compile(
    r"\d+(?:\.\d+)?\s*(?:ms|s|Hz|dB|°/s|°|%|V|A|rad|rpm|个|行|周期|倍|个百分点|脉冲)"
)
CAUSE_MARK = re.compile(r"因此|所以|说明|表明|导致|由于|因为|一致|解释|归因|假设|相符|吻合")
COMPARE_MARK = re.compile(
    r"偏差|相差|相比|由.{0,15}变为|提高|降低|增大|减小|偏大|偏小|个百分点|方向|高于|低于|大于|小于|一致|不一致|吻合|不符"
)
DECLINE_MARK = re.compile(
    r"不做.{0,6}归因|不做.{0,6}对比|无法.{0,8}(?:对比|归因)|缺少.{0,15}(?:理论|对照|参照|对比|数据)|未.{0,6}(?:验证|给出)"
)
FALSIFIABLE = re.compile(r"若[^。；]{0,80}(?:应|将|会|应当|预期)[^。；]{0,80}")
JUDGEMENT = re.compile(r"支持|不支持|削弱|尚不能判定|吻合|相符|一致|相反|不符|被排除|成立")
EXCLUSION = re.compile(r"排除")
QUOTED_HYP = re.compile(r"「[^」]{2,40}」")
NEED_MORE = re.compile(r"需补|需补充|尚不足以|无法|才能|缺少|未验证")
# 五槽位的槽位标记：用于识别「这段到底是不是分析段落」
SLOT_MARK = re.compile(r"\*\*现象\*\*|\*\*证据\*\*|\*\*对比\*\*|\*\*归因\*\*|\*\*排除\*\*|现象：|证据：|对比：|归因：|排除：")


def collect_caption_lines(lines: list[str]) -> set[str]:
    """收集**真实题注**：紧邻表格块的标题行（例：「表 3 拟合指标（L2）」）。

    只认「下一非空行是表格」的标题行。图片题注在草稿里是 `![说明](路径)` 行本身，
    由 analysis_paragraphs 单独跳过，不在这里收集。
    """
    caps: set[str] = set()
    for i, line in enumerate(lines):
        st = line.strip()
        if not st or st.startswith("|") or st.startswith("#"):
            continue
        if not re.match(r"^(表|图)\s*\d+", st):
            continue
        for j in range(i + 1, min(i + 4, len(lines))):
            nxt = lines[j].strip()
            if not nxt:
                continue
            if nxt.startswith("|"):
                caps.add(st)
            break
    return caps


def analysis_paragraphs(draft_text: str) -> tuple[list[tuple[str, str]], str]:
    """取「结果/分析」章里的正文段落 [(段落ID, 正文)]，跳过表格与存疑层。"""
    secs = sections(draft_text)
    targets = [
        (s, e, t)
        for lvl, t, s, e in secs
        if ("结果" in t or "分析" in t or "讨论" in t) and "存疑" not in t and "待补" not in t
    ]
    if not targets:
        return [], ""
    lines = draft_text.splitlines()
    caption_lines = collect_caption_lines(lines)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    titles: list[str] = []
    for s, e, title in targets:
        titles.append(title)
        cur: str | None = None
        buf: dict[str | None, list[str]] = {}
        order: list[str | None] = []
        for i in range(s, e + 1):
            line = lines[i - 1]
            m = re.match(r"\s*<!--\s*(P\d+)\s*-->\s*$", line)
            if m:
                cur = m.group(1)
                continue
            st = line.strip()
            if not st or st.startswith("#") or st.startswith("|"):
                continue
            # 图片块（![说明](路径)）不是分析段落：它既没有五槽位，也不该因为
            # 贴在某个段落 ID 下面就被当成该段落的正文来判槽位。
            if re.match(r"!\[[^\]]*\]\([^)]*\)\s*$", st):
                continue
            # 题注也不是分析段落。但**不能**按「以 表/图 + 数字开头」这种句法形状来放行：
            # 那样写出来的劣质分析段（例：「图 11 本段结论非常好，模型非常准确…」）会被静默跳过，
            # 五槽位门禁形同虚设。只跳过与真实题注**完全一致**的行——真实题注 = 紧邻表格块的标题行。
            if st in caption_lines:
                continue
            if cur not in buf:
                buf[cur] = []
                order.append(cur)
            buf[cur].append(st)
        for pid in order:
            key = pid or f"（无段落ID）@{s}"
            if key in seen:
                continue
            seen.add(key)
            out.append((key, "".join(buf[pid])))
    return out, "、".join(titles)


def check_slots(draft_text: str) -> Check:
    """结果分析五槽位：证据 → 对比 → 可证伪归因 → 点名排除。"""
    name = "结果分析五槽位（证据/对比/可证伪归因/点名排除）"
    paras, title = analysis_paragraphs(draft_text)
    if not paras:
        return Check(name, UNV, ["未找到「结果/分析」章，无法检查五槽位"], "")
    problems: list[str] = []
    for pid, body in paras:
        if len(body) < 20:
            continue
        evidence_ok = bool(FIGREF.search(body) or re.search(r"\bM\d{2}\b", body) or UNIT_NUM.search(body))
        if not evidence_ok:
            problems.append(f"{pid} 缺证据槽：没有图/表/指标引用，也没有带单位的量值")
        declines = bool(DECLINE_MARK.search(body))
        if not declines and not COMPARE_MARK.search(body):
            problems.append(f"{pid} 缺对比槽：只报了自己的数，没有差值与方向")
        if not CAUSE_MARK.search(body) or declines:
            continue
        if not FALSIFIABLE.search(body):
            problems.append(f"{pid} 归因不可证伪：缺「若…成立，应/将…观测到…」的写法")
        elif not JUDGEMENT.search(body):
            problems.append(f"{pid} 归因缺判定：没写支持/不支持/尚不能判定")
        if not EXCLUSION.search(body):
            problems.append(f"{pid} 缺排除槽：没有点名任何竞争假设")
        elif not (QUOTED_HYP.search(body) and NEED_MORE.search(body)):
            problems.append(f"{pid} 排除槽不合格：必须用「」点名具体竞争假设，并写清还差什么数据")
    if problems:
        return Check(name, FIX, problems, f"检查章：{title}，共 {len(paras)} 段")
    return Check(name, PASS, [], f"检查章：{title}，共 {len(paras)} 段五槽位齐备")


def check_readoffs(draft_text: str, card_text: str | None) -> Check:
    """正文分析章引用的每张图，卡片里必须有对应的 L2 读图记录。"""
    name = "读图闭合（引用的图都有读图记录）"
    if card_text is None:
        return Check(name, UNV, ["没有指标卡片，无法检查读图记录"], "")
    cited: set[str] = set()
    for lvl, title, s, e in sections(draft_text):
        if not any(k in title for k in ("结果", "分析", "总结", "结论", "讨论")):
            continue
        if "存疑" in title or "待补" in title:
            continue
        body = "\n".join(draft_text.splitlines()[s - 1 : e])
        for m in re.finditer(r"图\s*(\d+)", body):
            cited.add(f"图 {m.group(1)}")
    if not cited:
        return Check(name, PASS, [], "分析章没有引用任何图")
    sec = next(((s, e) for lvl, t, s, e in sections(card_text) if "读图记录" in t), None)
    if sec is None:
        return Check(
            name,
            FIX,
            [f"卡片没有「L2 读图记录」表，但正文引用了 {len(cited)} 张图：{'、'.join(sorted(cited, key=lambda x: int(x.split()[1])))}"],
            "",
        )
    s, e = sec
    recorded: set[str] = set()
    for line in card_text.splitlines()[s - 1 : e]:
        st = line.strip()
        if not st.startswith("|"):
            continue
        for m in re.finditer(r"图\s*(\d+)", st):
            recorded.add(f"图 {m.group(1)}")
    missing = sorted(cited - recorded, key=lambda x: int(x.split()[1]))
    if missing:
        return Check(
            name,
            FIX,
            [f"{g} 在正文分析章被引用，但卡片没有它的读图记录，不能当证据" for g in missing],
            f"引用 {len(cited)} 张图，有记录 {len(cited & recorded)} 张",
        )
    return Check(name, PASS, [], f"引用 {len(cited)} 张图，读图记录齐全")


def check_readoff_values(card_text: str | None) -> Check:
    """不同图读出完全相同的数值，必须在备注里写明已回原图复核。

    跨图复制是读图高频错误（把图 2 的值抄进图 18），机械上只表现为「两行数值相同」，
    本身无法断定对错，所以判 UNVERIFIED 而不是 NEEDS_FIXES：要么复核后写「经复核」，
    要么把值改对。
    """
    name = "读图数值雷同（跨图同值须复核）"
    if card_text is None:
        return Check(name, UNV, ["没有指标卡片，无法检查读图数值"], "")
    sec = next(((s, e) for lvl, t, s, e in sections(card_text) if "读图记录" in t), None)
    if sec is None:
        return Check(name, PASS, [], "卡片没有读图记录表，本项不适用")
    s, e = sec
    rows: list[tuple[str, str, str]] = []
    for line in card_text.splitlines()[s - 1 : e]:
        st = line.strip()
        if not st.startswith("|"):
            continue
        cells = [c.strip() for c in st.strip("|").split("|")]
        if len(cells) < 6:
            continue
        if not re.search(r"图\s*\d+", cells[0]):
            continue
        fig = re.sub(r"\s+", "", re.search(r"图\s*\d+", cells[0]).group(0))
        val = cells[2]
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", val):
            continue  # 【待补】、量程、纯文字都不参与比对
        if "." not in val:
            continue  # 500/3000/2500 这类整值多为工况设置，跨图相同很正常
        rows.append((fig, val, cells[5]))

    by_val: dict[str, list[tuple[str, str]]] = {}
    for fig, val, note in rows:
        by_val.setdefault(val, []).append((fig, note))

    problems = []
    for val, items in by_val.items():
        figs = {f for f, _ in items}
        if len(figs) < 2:
            continue
        if any("复核" in note for _, note in items):
            continue  # 有一行写了「经复核」就算这组已查过
        problems.append(
            f"读图值 {val} 在 {'、'.join(sorted(figs))} 中完全相同，疑似跨图复制；"
            f"需回原图复核，并在其中一行的备注写「经复核，与图 X 同值，非抄错」"
        )
    if problems:
        return Check(name, UNV, problems, f"共 {len(rows)} 条读图记录")
    return Check(name, PASS, [], f"共 {len(rows)} 条读图记录，无未复核的跨图同值")


def parse_baseline(text: str | None) -> dict | None:
    """从 格式基线.md 里取 ```json 围栏块（probe_template.py 的机器可读输出）。"""

    if not text:
        return None
    m = re.search(r"```json\s*\n(.*?)```", text, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def read_docx_structure(path: str | None) -> dict | None:
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    try:
        import docx
    except ImportError:
        return None
    try:
        d = docx.Document(str(p))
    except Exception:  # noqa: BLE001
        return None
    heads = []
    for para in d.paragraphs:
        st = para.style.name if para.style is not None else ""
        t = (para.text or "").strip()
        if not t:
            continue
        if st.lower().startswith("heading") or st.startswith("标题"):
            m = re.search(r"\d+", st)
            heads.append((int(m.group()) if m else 1, t))
    secs = [
        {
            "page_w_mm": round(s.page_width.mm, 1),
            "page_h_mm": round(s.page_height.mm, 1),
            "left_mm": round(s.left_margin.mm, 1),
            "right_mm": round(s.right_margin.mm, 1),
            "top_mm": round(s.top_margin.mm, 1),
            "bottom_mm": round(s.bottom_margin.mm, 1),
        }
        for s in d.sections
    ]
    return {"headings": heads, "sections": secs, "text": "\n".join(p.text for p in d.paragraphs)}


def _norm_head(t: str) -> str:
    s = re.sub(r"\s+", "", t or "")
    s = re.sub(r"^\s*\d+\s*[\.、．]\s*", "", s)
    return re.sub(r"[（(].*?[)）]", "", s)


def check_format(confirms: dict[str, str], baseline: dict | None, docx_struct: dict | None) -> Check:
    name = "格式（符合课程模板）"
    if baseline is None:
        if "格式" in confirms:
            return Check(name, PASS, [], f"审查记录确认：{confirms['格式']}")
        return Check(
            name,
            UNV,
            ["没有 格式基线.md，脚本无法与课程模板逐项比对"],
            "缺 格式基线（先跑 probe_template.py）",
        )
    if docx_struct is None:
        return Check(name, UNV, ["有格式基线但没有可读的 docx，无法比对"], "缺 docx")

    problems: list[str] = []
    bs, os_ = baseline.get("sections") or [], docx_struct.get("sections") or []
    if not bs:
        problems.append("格式基线里没有页面信息")
    elif not os_:
        problems.append("输出 docx 没有节信息")
    else:
        b, o = bs[0], os_[0]
        for k, label in (
            ("page_w_mm", "页宽"), ("page_h_mm", "页高"),
            ("left_mm", "左边距"), ("right_mm", "右边距"),
            ("top_mm", "上边距"), ("bottom_mm", "下边距"),
        ):
            if abs(float(b.get(k, 0)) - float(o.get(k, 0))) > 0.5:
                problems.append(f"{label}与模板不符：模板 {b.get(k)} mm，输出 {o.get(k)} mm")

    # 只比对一级标题：模板没有 Heading 2/3 样式时草稿的子节会退化成加粗段落，
    # 模板有这些样式时子节就是真标题——两种情况都不算「新增顶级章节」。
    want = {_norm_head(h["text"]) for h in baseline.get("headings", []) if h.get("level") == 1}
    got = {_norm_head(t) for lvl, t in docx_struct.get("headings", []) if lvl == 1}
    for w in sorted(want - got):
        problems.append(f"输出缺少模板一级标题：{w}")
    extra = sorted(got - want)
    if extra:
        problems.append("输出新增了模板没有的一级标题：" + "、".join(extra))

    if problems:
        return Check(name, FIX, problems, "页面与标题结构须与课程模板一致")
    if "格式" in confirms:
        return Check(name, PASS, [], f"脚本比对通过 + 审查记录确认：{confirms['格式']}")
    return Check(
        name,
        UNV,
        ["页面与标题结构已与模板比对一致，但字体/编号/版式细节脚本判断不了"],
        "缺 审查记录 的「格式」确认项",
    )


def check_review(review_text: str | None, confirms: dict[str, str]) -> Check:
    name = "独立审查"
    if review_text is None:
        return Check(name, UNV, ["没有审查记录"], "缺 审查记录.md")
    value = confirms.get("独立审查", "")
    if value and re.search(r"子代理|独立会话|未参与生成", value):
        return Check(name, PASS, [], f"审查记录确认：{value}")
    return Check(
        name,
        UNV,
        ["审查记录里没有说明审查者未参与生成（子代理 / 独立会话）"],
        "缺 审查记录 的「独立审查」确认项",
    )


def check_similarity(draft_path: str, baselines: list[str]) -> Check:
    name = "相似度（与往年报告）"
    if not baselines:
        return Check(name, UNV, ["没有往年报告基线，未做相似度检查"], "缺 基线")
    try:
        report = sim.compare(draft_path, baselines)
    except sim.CannotExecute as exc:
        return Check(name, UNV, [str(exc)], "无法执行")
    details = [
        f"{r['baseline']}: sequence={r['sequence_ratio']} line={r['line_ratio']} "
        f"ngram={r['ngram_ratio']} → {'需改写' if r['needs_revise'] else '未超阈值'}"
        for r in report["results"]
    ]
    if report["needs_revise"]:
        return Check(name, FIX, details, "超过 6.11 阈值，需重写")
    return Check(name, PASS, details, "未超阈值（保护性下限，不代表写得好）")


def check_word_fields(docx_path: str | None, confirms: dict[str, str], baseline: dict | None) -> Check:
    name = "Word 域（目录/页码）"
    if not docx_path:
        return Check(name, UNV, ["未提供 docx，无法检查域"], "缺 docx")
    p = Path(docx_path)
    if not p.exists():
        return Check(name, UNV, [f"docx 不存在：{p}"], "缺 docx")
    try:
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        return Check(name, UNV, [f"读不了 docx：{exc}"], "无法执行")
    has_toc = "TOC" in xml and "instrText" in xml

    # 课程模板本身没有目录时，插入目录就是伪造模板结构
    if baseline is not None and not baseline.get("toc_required", True):
        if has_toc:
            return Check(
                name,
                FIX,
                ["课程模板没有目录，输出里却出现了 TOC 域——这是伪造模板结构"],
                "模板保真优先于目录域",
            )
        if "Word 域" in confirms:
            return Check(name, PASS, [], f"未伪造目录 + 审查记录确认：{confirms['Word 域']}")
        return Check(
            name,
            UNV,
            ["模板无目录，已按模板保真未插入域；页码/版式仍需人工目视确认"],
            "缺 审查记录 的「Word 域」确认项",
        )

    if not has_toc:
        return Check(name, FIX, ["docx 里没有找到 TOC 域"], "模板要求目录时必须写 TOC 域")
    if "Word 域" in confirms:
        return Check(name, PASS, [], f"域已就位 + 审查记录确认：{confirms['Word 域']}")
    return Check(
        name,
        UNV,
        ["TOC 域已就位，但页码由 Word 计算：需人工 Ctrl+A 全选、F9 更新域后目视确认"],
        "缺 审查记录 的「Word 域」确认项",
    )


def check_reuse(draft_text: str, sources: list[str], forbid: list[str]) -> Check:
    """复用边界：报告必须**新写**的章节不得照搬预习报告等既有材料。

    预习报告里的实验原理、实验步骤属于同学自己的既有成果，报告里复用是正常的；
    但「结果与分析」「总结」必须是本次实验的新贡献，照搬即判 NEEDS_FIXES。
    """
    name = "复用边界（结果/总结不得照搬既有材料）"
    if not sources:
        return Check(name, UNV, ["没有提供可复用素材（预习报告等），未做复用边界检查"], "缺 复用素材")
    norm = lambda s: re.sub(r"\s+", "", s)
    src_lines: dict[str, set[str]] = {}
    for s in sources:
        p = Path(s)
        if not p.exists():
            continue
        try:
            # Use the shared reader so .docx sources are parsed as documents, not
            # as deflate-compressed ZIP bytes (which would silently never match).
            text = sim.read_text(p)
        except Exception:
            continue
        src_lines[p.name] = {norm(l) for l in text.splitlines() if len(norm(l)) >= 20}
    if not src_lines:
        return Check(name, UNV, ["可复用素材都读不到"], "无法执行")

    secs = sections(draft_text)
    guard: list[tuple[int, int, str]] = [
        (s, e, t) for _, t, s, e in secs if any(k in t for k in forbid)
    ]
    if not guard:
        return Check(
            name,
            FIX,
            ["草稿里找不到受保护的章节（" + "、".join(forbid) + "），复用边界无从判定"],
            "",
        )
    lines = draft_text.splitlines()
    hits: list[str] = []
    for s, e, title in guard:
        # Ranges are 1-based and inclusive; skip the heading line and include e.
        for i in range(s + 1, min(e, len(lines)) + 1):
            n = norm(lines[i - 1])
            if len(n) < 20:
                continue
            for fname, pool in src_lines.items():
                if n in pool:
                    hits.append(f"「{title}」L{i} 与 {fname} 重合 ← {lines[i - 1].strip()[:50]}")
    if hits:
        return Check(name, FIX, hits, f"受保护章节 {len(guard)} 个，复用素材 {len(src_lines)} 份")
    return Check(name, PASS, [], f"受保护章节 {len(guard)} 个均未照搬复用素材")


def check_traceability(selfcheck_text: str | None) -> Check:
    name = "可追溯（附自查说明）"
    if selfcheck_text is None:
        return Check(name, UNV, ["没有自查说明"], "缺 自查说明")
    required = ("数据来源", "已验证结论", "待验证假设", "人工修改")
    missing = [k for k in required if k not in selfcheck_text]
    if missing:
        return Check(name, FIX, [f"自查说明缺少：{k}" for k in missing], "")
    return Check(name, PASS, [], "自查说明四要素齐全")


def check_web_sources(draft_text: str, selfcheck_text: str | None) -> Check:
    name = "网络来源登记"
    urls = set(re.findall(r"https?://\S+", draft_text))
    web_phrases = ("据网上资料显示", "据网络资料", "网上资料显示")
    hits = [p for p in web_phrases if p in draft_text]
    if not urls and not hits:
        return Check(name, PASS, [], "正文没有网络来源")
    problems = []
    if hits:
        problems.extend(f"正文出现禁用表述「{p}」" for p in hits)
    if urls:
        if selfcheck_text is None:
            problems.append("正文有网络链接，但自查说明缺失，无法登记")
        else:
            for u in sorted(urls):
                if u not in selfcheck_text:
                    problems.append(f"正文链接未在自查说明登记：{u}")
            if "检索日期" not in selfcheck_text:
                problems.append("自查说明没有写检索日期")
    if problems:
        return Check(name, FIX, problems, "网络只做查证，且必须登记 URL + 检索日期 + 用途")
    return Check(name, PASS, [], f"{len(urls)} 个链接均已登记")


def check_examples(draft_text: str, examples_dir: str, draft_path: str) -> Check:
    name = "样例防火墙"
    d = Path(examples_dir)
    if not d.exists():
        return Check(name, PASS, [], "没有样例目录，无泄漏风险")
    norm = lambda s: re.sub(r"\s+", "", s)
    draft_lines = {norm(l) for l in draft_text.splitlines() if len(norm(l)) >= 20}
    self_path = Path(draft_path).resolve()
    hits = []
    for f in sorted(d.rglob("*.md")):
        if f.resolve() == self_path:
            continue
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            n = norm(line)
            if len(n) >= 20 and n in draft_lines:
                hits.append(f"{f.name} ← {line.strip()[:50]}")
    if hits:
        return Check(name, FIX, hits, "正文与样例出现长句重合；样例只可参考结构与句式")
    return Check(name, PASS, [], "与样例无长句重合")


# ---------- 主流程 ----------


def overall(checks: list[Check]) -> str:
    return max((c.status for c in checks), key=lambda s: SEVERITY[s])


def run(args) -> list[Check]:
    draft_text = read_optional(args.draft)
    if draft_text is None:
        raise SystemExit(f"读不到草稿：{args.draft}")
    items = split_items(draft_text)
    card_text = read_optional(args.card)
    review_text = read_optional(args.review)
    selfcheck_text = read_optional(args.selfcheck)
    confirms = parse_confirmations(review_text)
    baseline = parse_baseline(read_optional(args.format_baseline))
    docx_struct = read_docx_structure(args.docx)

    checks = [
        check_facts(items, card_text),
        check_figures(draft_text, card_text),
        check_readoffs(draft_text, card_text),
        check_readoff_values(card_text),
        check_logic(draft_text, confirms),
        check_slots(draft_text),
        check_placeholders(draft_text),
        check_banned(items, args.words),
        check_rubric(read_optional(args.rubric), draft_text),
        check_format(confirms, baseline, docx_struct),
        check_review(review_text, confirms),
        check_similarity(args.draft, args.baseline),
        check_reuse(draft_text, args.reuse_source, args.reuse_forbid),
        check_word_fields(args.docx, confirms, baseline),
        check_traceability(selfcheck_text),
        check_web_sources(draft_text, selfcheck_text),
        check_examples(draft_text, args.examples, args.draft),
    ]
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="实验报告确定性校验（三态门禁）")
    ap.add_argument("--draft", default="报告草稿.md")
    ap.add_argument("--card", default="指标卡片.md")
    ap.add_argument("--rubric", default="评分点清单.md")
    ap.add_argument("--selfcheck", default="自查说明.md")
    ap.add_argument("--review", default="审查记录.md")
    ap.add_argument("--docx", default=None, help="已渲染的 docx")
    ap.add_argument("--format-baseline", default="格式基线.md", help="probe_template.py 的产物")
    ap.add_argument("--baseline", action="append", default=[], help="往年他人报告，可重复；没有就留空")
    ap.add_argument("--reuse-source", action="append", default=[], help="可复用素材（预习报告等），可重复")
    ap.add_argument(
        "--reuse-forbid",
        action="append",
        default=None,
        help="这些章节不得照搬复用素材（默认：结果/分析/总结/结论）",
    )
    ap.add_argument("--examples", default=str(ROOT / "examples"))
    ap.add_argument("--words", default=str(ROOT / "references" / "禁用词与空话表.md"))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.reuse_forbid is None:
        args.reuse_forbid = ["结果", "分析", "总结", "结论"]

    checks = run(args)
    verdict = overall(checks)

    if args.json:
        print(
            json.dumps(
                {"verdict": verdict, "checks": [c.to_dict() for c in checks]},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"草稿：{args.draft}")
        for c in checks:
            print(f"[{c.status:<12}] {c.name}")
            if c.evidence:
                print(f"               证据：{c.evidence}")
            for d in c.details[:12]:
                print(f"               - {d}")
            if len(c.details) > 12:
                print(f"               …共 {len(c.details)} 条")
        print(f"总体结论：{verdict}")
        if verdict == UNV:
            print("提示：存在 UNVERIFIED 项，不得当作无条件可交付的终稿。")

    return {PASS: 0, FIX: 1, UNV: 2}[verdict]


if __name__ == "__main__":
    raise SystemExit(main())
