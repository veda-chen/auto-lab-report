# auto-lab-report

**DSH 专属的实验报告初稿插件（v0.3.0）。** 把「实验指导书 + 实验数据 + 课程模板」变成一份结构完整、逻辑闭环、没有空话、格式合规的**实验报告初稿（docx）**，并在交付前用机械门禁把自己查一遍。

面向工科本科生：自动化、计算机、电子、机电、通信这类课程里那些「要做实验、要写报告、老师按评分点给分」的活。

> **它不会替你编数据，也不会替你下结论。** 它是把「你已经做完的实验」整理成一份站得住的报告，不是把「你没做的实验」写成做过了。

![auto-lab-report v0.3.0 功能概览：实验材料 → 指标卡片 → 机械校验 → DOCX 初稿；PASS / NEEDS_FIXES / UNVERIFIED](docs/preview.png)

---

## 它保证什么，不保证什么

这条要先说清楚，因为它决定你能不能用它交作业。

**它保证的：**

- 正文里每个数字都能追到指标卡片，卡片追不到的一律不许写；
- 没有占位符（`【待补】`只允许出现在存疑层）、没有空话（禁用词表零命中）；
- 每个结论都能回指到证据，每条归因都有可证伪的写法；
- 章节结构与课程模板逐项对齐，表格带边框、图不被分页拆开；
- 跑不了的校验项**如实记 UNVERIFIED**，绝不计成 PASS。

**它不保证的：**

- **不保证物理正确。** 门禁查的是形式与结构，它不知道你的传递函数推得对不对。
- **不保证数据真实。** 它只搬运你给的卡片，卡片错了它跟着错。
- **不替你判断。** 半自动：它出初稿、列缺陷，最后交不交、改哪里，是人的事。
- 不提供任何规避 AI 检测的手段。老师对 AI 代写敏感是事实，别指望工具解决它。

---

## 在 DSH 里安装（推荐）

本仓库同时是一个 DSH bundle（`package.json` 声明 `dsh.bundle.patch`）。安装一次后，它在所有工作区可用：

1. DSH Desktop → **Plugins → Add plugin**，选择本目录（或用 Agent 的 `plugin_manager install_bundle` 指向这个目录）。
2. 在插件页启用「**实验报告助手**」。
3. 新会话里输入 `/auto-lab-report` 开始；需要跑确定性脚本时，Agent 会使用 **`auto_lab_report`** 工具。

`auto_lab_report` 的 action：`environment`（解释器与依赖探测）、`probe_template`、`validate`、`render_docx`、`extract_metrics`、`extract_sysid`、`extract_media`、`compare_similarity`、`read_bar_chart`。它统一解析 Python、以会话目录（或 `dir`）为基准，返回 `ok / exit_code / summary / data`；`validate` 直接返回 `verdict` 与逐项 `checks`，不需要自己拼 `--draft` 等参数。完整示例见 `SKILL.md` 顶部。

**v0.3 的轻量界面：** 用过 `auto_lab_report` 的会话里，输入框上方会出现可折叠的「实验报告进展」条。它由一份 Host 会话投影驱动（`autoLabReport`，只从工具结果重放，不扫文件、不调模型），显示：

- 5 个工具证据检查点：`P 环境探测`、`0 模板探测`、`2 数据/读图`、`5 机械校验`、`7 DOCX 渲染`（显示的是 `工具证据 n/5`，命令成功不代表报告合格）；
- 最近一次 `validate` 的三态门禁与计数（通过 / 未验证 / 待修）；
- 未验证项与待修项的名称与详情（单项最多展示前 4 条，其余给条数）。

门禁只代表最近一次成功的 `validate`；如果之后 `render_docx`、`probe_template`、`extract_media` 写盘，或 `write` / `edit` / `apply_patch` 改了文件，它会显示「待复核」；只读动作不会让门禁过期。一次无法解析结果的 `validate` 会替换掉旧门禁而不会保留旧的 PASS。面板只在有这些工具证据的会话里出现，不改变任何报告事实；写作、归因与独立审查仍需按阶段流程完成。只输入 `/auto-lab-report` 不会产生面板——要等第一次调用 `auto_lab_report`。

插件要求 DSH 0.3.0-rc.2（`engines.dsh: ^0.3.0-rc.2`），并需要本机能找到带 `python-docx` 的 Python（可用插件行的 `config.python` 或环境变量 `ALR_PYTHON` 指定）。插件无 npm 依赖、无安装脚本，只调用本仓库随包脚本，不上传数据。

## 运行边界与配置

- **遵循会话沙箱**：`auto_lab_report` 每次从 `ctx.sandboxPolicy` 解析当前会话模式。`read-only` 会拒绝 `probe_template` / `render_docx` / `extract_media` 等写盘动作；`workspace-write` 下，`dir`、所有显式路径参数以及原始 `args` 里的路径都必须落在当前会话的 `workspaceRoot` 或 `additionalWritableRoots` 内；受限模式通过 `ctx.sandbox.confine()` 启动 Python，不静默直连。`danger-full-access` 才直接运行。
- **只在本机执行**：会话的工作目录在远端/容器执行宿主上（`ctx.workingDirectory.host(session)` 有值）时拒绝运行，不会偷偷在 Host 本机跑。
- **子进程边界**：只保留 allow-list 环境变量（PATH、TEMP、系统目录等），不把 Host 的环境秘钥整体透传；每个子进程默认 120 秒超时、输出上限 8 MiB（`AUTO_LAB_REPORT_TIMEOUT` / `AUTO_LAB_REPORT_OUTPUT_LIMIT` 报错并终止）。
- **可选配置**：在 `cordis.patch.yml` 的 `auto-lab-report` 行 `config` 里可写 `python`、`timeoutMs`、`maxOutputBytes`；或设置 `ALR_PYTHON`、`ALR_TIMEOUT_MS`、`ALR_MAX_OUTPUT_BYTES`。当前没有导出可视化 Config 表单。

不想装插件时，仍可按下面方式把仓库当普通 skill 使用（但没有 `auto_lab_report` 工具和进展面板）：

## 不装插件：手动三步

```bash
# 1. 把 SKILL.md、templates/、references/、scripts/、examples/ 复制到
#    <工作区>/.dsh/skills/auto-lab-report/   （dsh）

# 2. 在对话里显式调用
/auto-lab-report

# 3. 按 SKILL.md 的阶段走：P 能力探测 → 0 材料接入 → … → 7 交付
```

第一次接触，先跑一遍 demo 看它到底产出什么：

```bash
python demo/run_demo.py
```

它会用 `examples/电机控制建模/`（全虚构示范值）现场造一份课程模板，跑完探测、渲染、门禁，产物落在 `demo/out/`。预期结果是 **退出码 2 / UNVERIFIED** —— 那是正确行为，不是失败，原因见下面「三态结论」。

依赖只有 Python 3.10+、`python-docx`；`pandas`、`numpy`、`openpyxl` 按提取/读表功能按需，读柱图需要 `Pillow`。**不要用系统里随便一个 `python`** —— 缺 `python-docx` 会失败，怎么解析解释器见 `references/运行环境适配.md`。

---

## 版本

| 版本 | 内容 |
|---|---|
| v0.1 | DSH bundle 壳：注册 `auto-lab-report` 技能（含 templates/references/scripts 资源基底）、中英文标题、图标与说明 |
| v0.2 | `auto_lab_report` Host 工具：封装 `probe_template` / `validate` / `render_docx` / `extract_metrics` / `extract_sysid` / `extract_media` / `compare_similarity` / `read_bar_chart`，自动解析 Python、返回结构化结果 |
| v0.3 | `presentationMeta` + `autoLabReport` 会话投影 + 输入框上方「实验报告进展」折叠条（工具证据检查点、最近门禁、未验证项/待修项） |

---

## 三态结论

每轮结束只有三种档位，没有第四种：

| 档位 | 含义 |
|---|---|
| `PASS` | 所有必查项都有证据且通过 |
| `NEEDS_FIXES` | 查出缺陷，逐条列出位置与错因 |
| `UNVERIFIED` | 有必查项**跑不了**（缺基线、缺环境、缺材料）|

第三种最容易被滥用成「假装通过」。本技能的铁律是：**跑不了就记 UNVERIFIED，不许记 PASS**。所以你会经常看到 UNVERIFIED —— 相似度要往年他人报告作基线，格式要有人在 Word 里目视一次，这些没有就是没有。

一份诚实标注 3 项 UNVERIFIED 的报告，比一份看起来完美但结论是编出来的报告安全得多。

---

## 门禁查什么

`scripts/validate.py` 共 17 项检查（插件里由 `auto_lab_report({action:"validate", dir:"产出"})` 调用）。典型输出：

```
[PASS        ] 事实一致（正文数字 = 指标卡片/白名单）
[PASS        ] 结果分析五槽位（证据/对比/可证伪归因/点名排除）
[PASS        ] 无空话（禁用词零命中）
[UNVERIFIED  ] 相似度（与往年报告）     ← 缺基线，不是缺陷
[PASS        ] 样例防火墙
总体结论：UNVERIFIED
```

它查得出：数字对不上卡片、图表引用了却没画、结论没有证据、归因不可证伪、套话、占位符外泄、格式偏离模板、伪造目录域、抄了样例。
它查不出：物理对不对、实验真不真、你的推理有没有道理 —— 这些留给独立审查和同学本人。

---

## 目录

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 技能正文：阶段状态机 + 铁律 + `auto_lab_report` 用法。**从这里开始读** |
| `templates/` | 报告骨架、指标卡片、评分点清单、运行记录、句式库 |
| `references/` | 运行环境适配、差异仲裁协议、归因假设库、禁用词表、来源质量、失败模式 |
| `scripts/` | 9 个脚本：探测模板 / 抽指标 / 读柱图 / 渲染 docx / 门禁 / 相似度 / 自测 |
| `index.js` | DSH Host 插件入口：注册技能、`auto_lab_report` 工具与 `autoLabReport` 会话投影 |
| `client.js` | DSH Client 插件：输入框上方的「实验报告进展」折叠条（读取 `autoLabReport` 会话投影） |
| `package.json` / `cordis.patch.yml` | DSH bundle 清单与插件行；`locale/`、`icon.svg` 为插件页显示资源 |
| `docs/` | 插件介绍页的预览图 `preview.png` 与中英文详情文档 `DETAIL.zh.md` / `DETAIL.md`（同图用于 README） |
| `examples/` | 一份完整示范（虚构值），只可参考结构与句式 |
| `demo/` | 一条命令跑通全链路，看它实际产出什么 |

---

## 开发与测试

```bash
python scripts/selftest.py   # 脚本回归自测，全部断言通过、退出码 0
python demo/run_demo.py      # 端到端链路，门禁预期退出码 2（UNVERIFIED）
node scripts/selftest_plugin.mjs   # Host 投影/沙箱边界回归（需 Node 22+）
```

改了 `index.js` / `client.js` 后还需要在 DSH 里重载插件：`plugin_manager` 对 `dsh-auto-lab-report` 执行 `set_bundle(enabled: true)` 会刷新本地链接的改动；再用新会话或调用一次 `auto_lab_report` 确认技能目录、工具与进展面板都已出现。`node --check index.js` / `node --check client.js` 只做语法检查，不等于 UI 渲染验证。

---

## 已知限制（说实话的部分）

- **只在一份真实课程材料上跑通过**（自动化专业「反馈系统工程设计」实验二）。换第二份他人材料复跑这件事还没做，所以「通用技能」这四个字目前只有一份证据；内容生成质量仍在迭代。
- **DSH 专属，且只在 0.3.0-rc.2 实测**。Claude Code / Codex 不是当前交付目标，`references/运行环境适配.md` §4 的其它 harness 记录仅是历史实测。
- **中文优先**。禁用词表与部分门禁规则绑中文措辞，换英文材料需要换词表，扩展点见 `CONTRIBUTING.md`。
- **Word 相关能力强依赖环境**。docx 渲染跨平台可用；PDF 版式目视需要 Word 或 LibreOffice，没有就如实记 UNVERIFIED。
- **进展面板是工具证据面板，不是质量认证**。它由 `auto_lab_report` 的 `meta` 与可识别的文件修改工具结果重放得出；无法识别 `pwsh` 等任意程序的写文件行为，`工具证据 5/5` 或一条 `PASS` 都不能替代人工核对、Word 目视和独立审查。界面已做 live 槽位与投影校验，尚未做逐页截图确认。

---

## 许可

MIT，见 `LICENSE`。
