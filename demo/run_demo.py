"""一条命令跑完最小闭环：造课程模板 -> 探格式基线 -> 渲染 docx -> 跑机械门禁。

为什么要这个脚本：README 说一千句「它能把指导书变成 docx 初稿」，不如让读者自己跑一遍。
本脚本用 `examples/电机控制建模/`（全为虚构示范值）当材料，现场造一份形态真实的课程模板
（一级标题 + 一句填写说明），把整条链路跑通，最后打印门禁的逐项结果。

预期结局：**退出码 2、总体 UNVERIFIED**。这不是失败——相似度项缺往年报告基线，
按铁律只能记 UNVERIFIED。技能的价值恰恰在这里：它不会为了好看把自己说成 PASS。

用法（在仓库根目录）：
    python demo/run_demo.py                 # 产物写到 demo/out/
    python demo/run_demo.py --keep          # 保留中间产物便于查看
    python demo/run_demo.py --out <目录>    # 指定输出目录
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
SAMPLE = REPO / "examples" / "电机控制建模"

MD_FILES = ("指标卡片.md", "报告草稿.md", "评分点清单.md", "自查说明.md", "审查记录.md")


def _prepare_draft(text: str) -> str:
    """把样例草稿整成渲染器认的形态。

    真实课程模板的「实验名称」在前置信息行里，正文第一章就是「1 实验目的」；
    本样例的草稿为了在文件夹里单独可读，多写了一行总标题、章节用 `##` 分级。
    渲染器（`render_docx.py --mode sections`）的约定是**一级标题即章节**，所以在
    demo 的这份副本上做两步无损变换：剥掉总标题、把标题整体提升一级。
    **只影响 demo 产物，不改样例原件。**
    """
    lines = text.splitlines()

    # 1) 剥掉开头的一级标题（若有）
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if line.startswith("# ") and not line.startswith("## "):
            lines = lines[i + 1:]
        break

    # 2) 标题整体提升一级：`### x` -> `## x`，`## x` -> `# x`
    out = []
    for line in lines:
        m = re.match(r"^(#{2,6})\s+(.*)$", line)
        if m:
            out.append("#" * (len(m.group(1)) - 1) + " " + m.group(2))
        else:
            out.append(line)
    return "\n".join(out).lstrip("\n")


def build_template(draft_text: str, out_path: Path) -> list[str]:
    """按草稿的 `## ` 标题造一份课程模板：每个标题 + 一句填写说明。"""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    titles = [ln[2:].strip() for ln in draft_text.splitlines() if ln.startswith("# ")]
    if not titles:
        raise SystemExit("草稿里没有 `## ` 章节标题，无法生成模板")

    d = docx.Document()
    normal = d.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    # 前置信息行：模仿真实课程模板，由同学自己填
    info = d.add_paragraph("学院／专业／班级／姓名／实验日期／指导老师：")
    info.alignment = WD_ALIGN_PARAGRAPH.LEFT

    blank = d.add_paragraph()

    for t in titles:
        d.add_heading(t, level=1)
        d.add_paragraph("（此处填写本节内容）")

    # 页脚 PAGE 域：真实课程模板通常带页码，渲染脚本不造域，靠模板继承
    footer_p = d.sections[0].footer.paragraphs[0]
    footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    footer_p._p.append(fld)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    d.save(out_path)
    return titles


def run(cmd: list[str], title: str) -> subprocess.CompletedProcess:
    print(f"\n=== {title} ===")
    print("$ " + " ".join(Path(c).name if c.endswith(".py") else c for c in cmd[:3]) + " ...")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr.strip():
        print("[stderr]", proc.stderr.rstrip()[:2000])
    return proc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="跑通最小闭环，验证技能链路可用")
    ap.add_argument("--out", default=str(REPO / "demo" / "out"), help="产物目录")
    ap.add_argument("--keep", action="store_true", help="保留中间产物（默认也保留，此开关仅为语义显式）")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    missing = [f for f in MD_FILES if not (SAMPLE / f).exists()]
    if missing:
        raise SystemExit(f"样例材料缺失：{', '.join(missing)}")

    print(f"仓库：{REPO}")
    print(f"材料：{SAMPLE}")
    print(f"产物：{out}")

    # 1) 把样例摊到产物目录，并把草稿的总标题剥掉
    for f in MD_FILES:
        shutil.copy2(SAMPLE / f, out / f)
    draft = out / "报告草稿.md"
    draft.write_text(_prepare_draft(draft.read_text(encoding="utf-8")), encoding="utf-8", newline="")

    # 2) 造模板 + 探基线
    template = out / "实验报告模板.docx"
    titles = build_template(draft.read_text(encoding="utf-8"), template)
    print(f"\n已生成课程模板：{len(titles)} 个一级标题 -> {template.name}")

    baseline = out / "格式基线.md"
    probe = run(
        [sys.executable, str(SCRIPTS / "probe_template.py"),
         "--template", str(template), "--out", str(baseline)],
        "阶段 0：探测模板真实结构",
    )
    if probe.returncode != 0:
        print("\n模板探测失败，链路中断。")
        return probe.returncode

    # 3) 渲染 docx
    docx_out = out / "实验报告.docx"
    render = run(
        [sys.executable, str(SCRIPTS / "render_docx.py"),
         "--template", str(template), "--draft", str(draft),
         "--out", str(docx_out), "--mode", "sections"],
        "阶段 7：渲染 docx",
    )
    if render.returncode != 0:
        print("\n渲染自检未通过，链路中断。")
        return render.returncode

    # 4) 机械门禁
    #
    # 关于 `--examples`：样例防火墙的作用是「正文不许抄 examples/ 里的示范文本」。
    # 本 demo 的输入材料**本身就是那份样例**，直接比对必然自撞（而且它撞得对——正文
    # 确实逐句来自样例），所以这里把比对目录指到空目录，只演示链路本身。
    # 真实使用时不要传这个参数，默认就比对仓库的 examples/。
    empty_examples = out / "_no_sample_text"
    empty_examples.mkdir(exist_ok=True)

    gate = run(
        [sys.executable, str(SCRIPTS / "validate.py"),
         "--draft", str(draft),
         "--card", str(out / "指标卡片.md"),
         "--rubric", str(out / "评分点清单.md"),
         "--selfcheck", str(out / "自查说明.md"),
         "--review", str(out / "审查记录.md"),
         "--docx", str(docx_out),
         "--format-baseline", str(baseline),
         "--examples", str(empty_examples)],
        "阶段 5：机械门禁",
    )

    print("\n" + "=" * 60)
    print(f"门禁退出码：{gate.returncode}")
    if gate.returncode == 2:
        print("结论：UNVERIFIED —— 这是**预期结局**，不是失败。")
        print("本环境缺三样东西，各自都该记 UNVERIFIED，不许记 PASS：")
        print("  · 相似度    —— 没有往年他人报告作基线")
        print("  · 格式      —— 没有人在 Word 里目视确认过版式")
        print("  · 复用边界  —— 没有提供可复用的既有材料（预习报告等）")
        print("这正是三态结论的意义：跑不了的必查项，如实说跑不了。")
        print(f"\n产物在：{out}")
        print("打开 `实验报告.docx` 看它实际交付什么；再对照 `格式基线.md` 看模板结构。")
        return 0
    if gate.returncode == 0:
        print("结论：PASS —— 全项通过（需要补齐相似度基线、格式人工确认与复用素材）。")
        return 0
    print("结论：NEEDS_FIXES —— 门禁发现缺陷，逐条见上方输出。")
    print("这同样是有用的输出：把它当成「技能挡下了什么」的演示。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
