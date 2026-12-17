#!/usr/bin/env python3
"""维护者自测：把校验器、相似度、指标提取、docx 渲染的关键行为跑一遍。

不是给同学用的，是给维护者改脚本后回归用的。跑法（解释器按 references/运行环境适配.md §3.1 解析）：

    & $py scripts\\selftest.py

全部断言通过时退出码 0；任何一条不成立就抛 AssertionError（退出码 1）。
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "电机控制建模"
TMP = Path(tempfile.gettempdir()) / "alr_selftest"
PY = sys.executable

if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True)


def run_validate(**kw):
    args = [PY, str(ROOT / "scripts" / "validate.py"), "--json"]
    for k, v in kw.items():
        if v is None:
            continue
        args += [f"--{k}"] + (v if isinstance(v, list) else [v])
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode == 3:
        raise SystemExit(f"validate 用法/读取错误: {p.stderr}")
    return json.loads(p.stdout), p.returncode


def status_map(rep):
    return {c["check"].split("（")[0].split("(")[0]: c["status"] for c in rep["checks"]}


base = {
    "draft": str(EX / "报告草稿.md"),
    "card": str(EX / "指标卡片.md"),
    "rubric": str(EX / "评分点清单.md"),
    "selfcheck": str(EX / "自查说明.md"),
    "review": str(EX / "审查记录.md"),
}

# ---------- A. 样例原样：必须如实 UNVERIFIED ----------
repA, codeA = run_validate(**base)
smA = status_map(repA)
print("A 总体:", repA["verdict"], "exit", codeA)
assert repA["verdict"] == "UNVERIFIED", repA["verdict"]
for must_pass in ("事实一致", "图表闭合", "无占位符", "无空话", "评分点覆盖", "结果分析五槽位", "读图闭合", "读图数值雷同"):
    assert smA[must_pass] == "PASS", (must_pass, smA[must_pass])
for must_unverified in ("格式", "相似度", "Word 域"):
    assert smA[must_unverified] == "UNVERIFIED", (must_unverified, smA[must_unverified])

# ---------- B. 缺陷样本：必须 NEEDS_FIXES ----------
bad = TMP / "bad_draft.md"
text = (EX / "报告草稿.md").read_text(encoding="utf-8")
text = text.replace(
    "实测上升时间 0.42 s，理论计算 0.31 s",
    "实测上升时间 0.55 s，理论计算 0.31 s，实验成功",
)
text = text.replace("调节时间 0.86 s 的判据", "【待补】调节时间 0.86 s 的判据")
text = text.replace("阶跃响应曲线见 图 1。", "阶跃响应曲线见 图 1 与 图 9，详见 http://example.com/a 。")
bad.write_text(text, encoding="utf-8")

bad_rubric = TMP / "bad_rubric.md"
rtext = (EX / "评分点清单.md").read_text(encoding="utf-8")
rtext = rtext.replace(
    "| P12 / P13 | 两处均含偏差量与方向 | 已覆盖 |",
    "| P99 | 两处均含偏差量与方向 | 已覆盖 |",
)
bad_rubric.write_text(rtext, encoding="utf-8")

repB, codeB = run_validate(**{**base, "draft": str(bad), "rubric": str(bad_rubric)})
smB = status_map(repB)
print("B 总体:", repB["verdict"], "exit", codeB)
assert repB["verdict"] == "NEEDS_FIXES", repB["verdict"]
for must in ("事实一致", "图表闭合", "无占位符", "无空话", "评分点覆盖", "网络来源登记"):
    assert smB[must] == "NEEDS_FIXES", (must, smB[must])

# ---------- C. 补齐证据后可达 PASS ----------
import docx  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

docx_path = TMP / "out.docx"
d = docx.Document()
d.add_heading("直流电机建模与调速 实验报告", level=1)
p = d.add_paragraph()
run = p.add_run()
fld = OxmlElement("w:fldChar")
fld.set(qn("w:fldCharType"), "begin")
instr = OxmlElement("w:instrText")
instr.set(qn("xml:space"), "preserve")
instr.text = r'TOC \o "1-3" \h \z \u'
end = OxmlElement("w:fldChar")
end.set(qn("w:fldCharType"), "end")
for el in (fld, instr, end):
    run._r.append(el)
d.add_paragraph("正文占位")
d.save(str(docx_path))

review_full = TMP / "review_full.md"
review_full.write_text(
    "# 审查记录\n"
    "审查方式：干净上下文子代理，未参与生成。\n"
    "- 格式：已目视确认符合课程模板\n"
    "- 独立审查：由干净上下文子代理执行，未参与生成\n"
    "- 逻辑闭环：已逐条确认结论可回指证据链\n"
    "- 可追溯：自查说明已附\n"
    "- Word 域：已 Ctrl+A、F9 更新域并目视确认页码正确\n",
    encoding="utf-8",
)

baseline = TMP / "baseline.md"
baseline.write_text(
    "# 往年报告（测试基线）\n\n"
    "本文件内容与本次草稿刻意不同，用于验证相似度检查在无雷同时不误报。\n"
    "章节安排、句式与数值均与本次实验无关。\n",
    encoding="utf-8",
)

repC, codeC = run_validate(
    **{
        **base,
        "review": str(review_full),
        "docx": str(docx_path),
        "baseline": [str(baseline)],
        "reuse-source": [str(baseline)],
    }
)
print("C 总体:", repC["verdict"], "exit", codeC)
assert repC["verdict"] == "PASS", repC["verdict"]
assert status_map(repC)["复用边界"] == "PASS", status_map(repC)["复用边界"]

# ---------- D/E. 相似度：雷同判改写、无基线判 UNVERIFIED ----------
same = TMP / "same_baseline.md"
same.write_text((EX / "报告草稿.md").read_text(encoding="utf-8"), encoding="utf-8")
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "compare_similarity.py"), "--draft", str(EX / "报告草稿.md"),
     "--baseline", str(same), "--json"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
repD = json.loads(p.stdout)
print("D 雷同 exit", p.returncode, "needs_revise", repD["needs_revise"])
assert p.returncode == 1 and repD["needs_revise"]

p = subprocess.run(
    [PY, str(ROOT / "scripts" / "compare_similarity.py"), "--draft", str(EX / "报告草稿.md")],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("E 无基线 exit", p.returncode)
assert p.returncode == 2

# ---------- F. docx 渲染：TOC 域 + 分节 + 前置页脚去 PAGE ----------
tpl = TMP / "课程模板.docx"
t = docx.Document()
t.add_paragraph("封面")
t.add_paragraph("目录")
t.add_paragraph("{{正文}}")
fp = t.sections[0].footer.paragraphs[0]
fp.text = "第 "
r = fp.add_run()
for tag, attr, val, txt in (
    ("w:fldChar", "w:fldCharType", "begin", None),
    ("w:instrText", "xml:space", "preserve", "PAGE"),
    ("w:fldChar", "w:fldCharType", "end", None),
):
    el = OxmlElement(tag)
    el.set(qn(attr), val)
    if txt:
        el.text = txt
    r._r.append(el)
fp.add_run(" 页")
t.save(str(tpl))

rendered = TMP / "实验报告.docx"
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "render_docx.py"), "--mode", "anchor",
     "--template", str(tpl),
     "--draft", str(EX / "报告草稿.md"), "--out", str(rendered)],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("F 渲染 exit", p.returncode)
assert p.returncode == 0, p.stdout + p.stderr

rd = docx.Document(str(rendered))
assert len(rd.sections) >= 2, "未分节"
assert "PAGE" not in rd.sections[0].footer._element.xml, "前置节页脚仍带 PAGE 域"
assert "PAGE" in rd.sections[-1].footer._element.xml, "正文节页脚缺 PAGE 域"
pgnum = rd.sections[-1]._sectPr.find(qn("w:pgNumType"))
assert pgnum is not None and pgnum.get(qn("w:start")) == "1", "正文页码未从 1 重编"
assert "TOC" in rd.element.body.xml and "instrText" in rd.element.body.xml, "缺 TOC 域"
assert "<!--P" not in "\n".join(x.text for x in rd.paragraphs), "段落 ID 泄漏"

repF, codeF = run_validate(**{**base, "docx": str(rendered)})
print("F Word 域:", status_map(repF)["Word 域"])
assert status_map(repF)["Word 域"] == "PASS"

# ---------- G. L1 指标提取：与解析解对照 + 诚实失败 ----------
csv_path = TMP / "step.csv"
wn, zeta, amp, dt = 10.0, 0.5, 1.0, 0.001
lines = ["t,speed"]
for k in range(3001):
    tt = k * dt
    if tt < 0.05:
        y = 0.0
    else:
        s = tt - 0.05
        wd = wn * math.sqrt(1 - zeta ** 2)
        y = amp * (1 - math.exp(-zeta * wn * s) *
                   (math.cos(wd * s) + zeta / math.sqrt(1 - zeta ** 2) * math.sin(wd * s)))
    lines.append(f"{tt:.6f},{y:.9f}")
csv_path.write_text("\n".join(lines), encoding="utf-8")

p = subprocess.run(
    [PY, str(ROOT / "scripts" / "extract_metrics.py"), "--input", str(csv_path),
     "--time-col", "t", "--value-col", "speed", "--step", "1.0", "--setpoint", "1.0", "--json"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("G 提取 exit", p.returncode)
assert p.returncode == 0, p.stdout + p.stderr
repG = json.loads(p.stdout)
wd = wn * math.sqrt(1 - zeta ** 2)
expect_tp = math.pi / wd + 0.05
expect_mp = math.exp(-zeta * math.pi / math.sqrt(1 - zeta ** 2)) * 100
m = repG["results"]["speed"]
got_tp = float(m["peak_time"])
got_mp = float(m["overshoot"])
print(f"   峰值时间 {got_tp:.4f}（解析 {expect_tp:.4f}） 超调 {got_mp:.2f}%（解析 {expect_mp:.2f}%）")
assert abs(got_tp - expect_tp) < 0.005, (got_tp, expect_tp)
assert abs(got_mp - expect_mp) < 0.2, (got_mp, expect_mp)

badcsv = TMP / "bad.csv"
badcsv.write_text("a,b\n1,2\n", encoding="utf-8")
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "extract_metrics.py"), "--input", str(badcsv),
     "--time-col", "t", "--value-col", "speed"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("G 缺列 exit", p.returncode)
assert p.returncode == 2

# ---------- H. 真实课程模板形态：只有标题+填写说明，无锚点、无目录 ----------
tpl2 = TMP / "真实课程模板.docx"
t2 = docx.Document()
t2.add_paragraph("反馈系统工程设计实验")
t2.add_paragraph("实验名称________________  实验日期__________")
for title, hint in (
    ("1. 实验原理简介", "对实验和背景内容进行简单的描述。"),
    ("2. 实验结果与分析", "记录下实验要求的相关数据，描述图文并茂进行分析。"),
    ("3. 总结", "描述实验结论或心得体会。"),
):
    t2.add_heading(title, level=1)
    t2.add_paragraph(hint)
t2.save(str(tpl2))

base_h = TMP / "格式基线.md"
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "probe_template.py"), "--template", str(tpl2), "--out", str(base_h)],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("H 探测 exit", p.returncode)
assert p.returncode == 0, p.stdout + p.stderr
btext = base_h.read_text(encoding="utf-8")
assert '"toc_required": false' in btext, "应判定模板不要求目录"
assert '"body_anchor_found": false' in btext, "应判定模板无正文锚点"

draft_h = TMP / "草稿_真实模板.md"
draft_h.write_text(
    "# 1. 实验原理简介\n\n<!--P1-->\n原理正文一句。\n\n"
    "# 2. 实验结果与分析\n\n<!--P2-->\n结果正文引用 图1。\n\n"
    "## 2.1 细分\n\n<!--P3-->\n细分正文。\n\n"
    "# 3. 总结\n\n<!--P4-->\n总结句引用 图1。\n\n"
    "### 存疑层\n\n<!--P5-->\n【待补】缺采样时间列。\n",
    encoding="utf-8",
)
out_h = TMP / "实验报告_真实模板.docx"
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "render_docx.py"), "--template", str(tpl2),
     "--draft", str(draft_h), "--out", str(out_h), "--front", "实验名称=系统辨识与模型验证"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("H 渲染 exit", p.returncode)
assert p.returncode == 0, p.stdout + p.stderr
rd2 = docx.Document(str(out_h))
assert "TOC" not in rd2.element.body.xml, "模板无目录却伪造了 TOC 域"
heads2 = [
    x.text.strip()
    for x in rd2.paragraphs
    if (x.style.name or "") == "Heading 1"
]
assert heads2 == ["1. 实验原理简介", "2. 实验结果与分析", "3. 总结"], heads2
full2 = "\n".join(x.text for x in rd2.paragraphs)
assert "对实验和背景内容进行简单的描述。" not in full2, "模板填写说明未被替换"
assert "原理正文一句。" in full2 and "细分正文。" in full2, "正文未写入"
assert "系统辨识与模型验证" in full2, "前置信息行未填充"

repH, codeH = run_validate(
    **{
        **base,
        "draft": str(draft_h),
        "docx": str(out_h),
        "format-baseline": str(base_h),
        "review": str(review_full),
        "baseline": [str(baseline)],
        "reuse-source": [str(baseline)],
    }
)
smH = status_map(repH)
print("H 格式:", smH["格式"], " Word 域:", smH["Word 域"], " 总体:", repH["verdict"])
assert smH["格式"] == "PASS", smH["格式"]
assert smH["Word 域"] == "PASS", smH["Word 域"]

# 草稿新增模板没有的一级标题 → 必须报错，不得悄悄加章
draft_bad = TMP / "草稿_多一章.md"
draft_bad.write_text(
    "# 1. 实验原理简介\n\n<!--P1-->\n原理正文一句。\n\n"
    "# 2. 实验结果与分析\n\n<!--P2-->\n结果正文。\n\n"
    "# 3. 总结\n\n<!--P3-->\n总结句。\n\n"
    "# 4. 我自己加的章\n\n<!--P4-->\n不该出现。\n",
    encoding="utf-8",
)
p = subprocess.run(
    [PY, str(ROOT / "scripts" / "render_docx.py"), "--template", str(tpl2),
     "--draft", str(draft_bad), "--out", str(TMP / "bad.docx")],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
print("H 多余章节 exit", p.returncode)
assert p.returncode == 2, p.stdout + p.stderr

# ---------- I. 五槽位门禁：归因不可证伪 / 排除句不点名假设 → NEEDS_FIXES ----------
slotbad = TMP / "slot_bad.md"
stext = (EX / "报告草稿.md").read_text(encoding="utf-8")
stext = stext.replace(
    "若「忽略粘滞摩擦」成立，阻尼增大时超调应小于理论值；本次观测到超调大于理论值，方向相反，因此不支持该假设。\n"
    "但当前数据尚不足以排除「转动惯量标定值偏小」，需补充不同负载惯量下的阶跃实验才能区分。",
    "这说明超调偏大与摩擦有关，其他因素可能性不大。",
)
slotbad.write_text(stext, encoding="utf-8")
repI, codeI = run_validate(**{**base, "draft": str(slotbad)})
smI = status_map(repI)
print("I 五槽位:", smI["结果分析五槽位"], "总体:", repI["verdict"])
assert smI["结果分析五槽位"] == "NEEDS_FIXES", smI["结果分析五槽位"]
assert repI["verdict"] == "NEEDS_FIXES", repI["verdict"]

# ---------- J. 读图闭合：正文引用了卡片没有读图记录的图 → NEEDS_FIXES ----------
nocard = TMP / "card_no_readoff.md"
ctext = (EX / "指标卡片.md").read_text(encoding="utf-8")
ctext = re.sub(r"## L2 读图记录.*?(?=\n## )", "", ctext, flags=re.S)
nocard.write_text(ctext, encoding="utf-8")
repJ, codeJ = run_validate(**{**base, "card": str(nocard)})
smJ = status_map(repJ)
print("J 读图闭合:", smJ["读图闭合"], "总体:", repJ["verdict"])
assert smJ["读图闭合"] == "NEEDS_FIXES", smJ["读图闭合"]

# ---------- K. 读图数值雷同：跨图同值且备注未复核 → UNVERIFIED ----------
dupcard = TMP / "card_dup_readoff.md"
ctext = (EX / "指标卡片.md").read_text(encoding="utf-8")
ctext = ctext.replace(
    "| 图 1 | 超调量 | 12.5 | % | 3 位有效数字 | 阶跃响应峰值；上升时间与调节时间由 L1 脚本计算，不读图 |",
    "| 图 1 | 超调量 | 12.5 | % | 3 位有效数字 | 阶跃响应峰值；上升时间与调节时间由 L1 脚本计算，不读图 |\n"
    "| 图 3 | 峰值电压 | 12.5 | V | 2 位有效数字 | 阶跃峰值 |",
)
dupcard.write_text(ctext, encoding="utf-8")
repK, codeK = run_validate(**{**base, "card": str(dupcard)})
smK = status_map(repK)
print("K 读图雷同:", smK["读图数值雷同"], "总体:", repK["verdict"])
assert smK["读图数值雷同"] == "UNVERIFIED", smK["读图数值雷同"]

# 复核后写了「经复核」就应放行
okcard = TMP / "card_dup_reviewed.md"
okcard.write_text(
    ctext.replace("| 图 3 | 峰值电压 | 12.5 | V | 2 位有效数字 | 阶跃峰值 |",
                  "| 图 3 | 峰值电压 | 12.5 | V | 2 位有效数字 | 阶跃峰值；经复核，与图 1 同值，非抄错 |"),
    encoding="utf-8",
)
repK2, codeK2 = run_validate(**{**base, "card": str(okcard)})
smK2 = status_map(repK2)
print("K 复核后:", smK2["读图数值雷同"], "总体:", repK2["verdict"])
assert smK2["读图数值雷同"] == "PASS", smK2["读图数值雷同"]

# ---------- L. 回归：.docx 复用、子标题范围、末行、代码块、编号 ----------
sys.path.insert(0, str(ROOT / "scripts"))
import validate as V  # noqa: E402
import render_docx as R  # noqa: E402
import extract_metrics as EM  # noqa: E402

reuse_docx = TMP / "reuse_source.docx"
rd = docx.Document()
reuse_sentence = "这一段文字来自预习报告并在结果章节原样复现，长度明显超过二十个字。"
rd.add_paragraph(reuse_sentence)
rd.save(str(reuse_docx))
rr = V.check_reuse("## 总结\n\n" + reuse_sentence + "\n\n收尾的一行。\n", [str(reuse_docx)], ["总结"])
assert rr.status == "NEEDS_FIXES", rr.details
assert V.check_placeholders("## 存疑层\n\n### Q1 温度\n\n【待补】缺温度数据\n").status == "PASS"
assert V.check_logic(
    "## 3. 总结\n\n### 3.1 结论\n\n<!--P1-->\n这一段完全没有证据。\n",
    {"逻辑闭环": "测试确认"},
).status == "NEEDS_FIXES"
blocks = list(R.parse_blocks("正文\n```python\n# 这是代码注释\nx = 1\n```\n1. 第一步\n2. 第二步\n"))
assert [b[0] for b in blocks] == ["para", "code", "code", "para", "para"], blocks
assert blocks[-1][1] == "2. 第二步"
tt = [10.0 + i * 0.01 for i in range(1001)]
yy = [1 - math.exp(-(x - 10.0) / 0.2) for x in tt]
mm = EM.compute(tt, yy, 1.0, 0.02, 0.1, 0.9, 1.0)
assert abs(mm["t_origin"] - 10.0) < 1e-9 and abs(mm["t_end"] - 10.0) < 1e-6, (mm["t_origin"], mm["t_end"])
print("L 回归：.docx 复用/子标题/末行/代码块/时间原点通过")

print("\n全部断言通过")
