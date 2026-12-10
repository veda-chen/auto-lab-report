# 样例：电机控制建模

> **本目录的数值全部为示范用的虚构值**，只用于展示流程、文件结构与校验链路。
> **不得当作任何真实实验的默认事实**——`validate.py` 的样例防火墙会检查正文与本目录的长句重合，命中即报错。

## 怎么用

1. 按 `SKILL.md` 的阶段走一遍，产物文件名与本目录一致。
2. 跑校验（**必须用 runtime Python，不要写 `python`**，见 `references/运行环境适配.md` §3.1）：

```powershell
$py = Join-Path $env:DSH_HOME 'dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
& $py scripts\validate.py --draft examples\电机控制建模\报告草稿.md `
    --card examples\电机控制建模\指标卡片.md `
    --rubric examples\电机控制建模\评分点清单.md `
    --selfcheck examples\电机控制建模\自查说明.md `
    --review examples\电机控制建模\审查记录.md
```

3. 预期结论：**UNVERIFIED**。因为本样例没有渲染 docx、也没有往年报告基线——这正是三态门禁该有的表现：
   跑不了的必查项记 UNVERIFIED，**不许记成 PASS**。

4. 想看 docx 渲染与 L1 提取怎么跑，见 `SKILL.md` 阶段 2 / 阶段 7；维护者可直接跑 `scripts\selftest.py`（本样例会被自动用作断言输入）。

## 文件

| 文件 | 说明 |
|---|---|
| `指标卡片.md` | 事实层唯一数据源，含冲突登记与存疑层 |
| `报告草稿.md` | 三层锁定成文，带段落 ID |
| `评分点清单.md` | 12 条可判定特征 |
| `自查说明.md` | 数据来源 / 已验证结论 / 待验证假设 / 人工修改记录 |
| `审查记录.md` | 独立审查的确认项与未确认项 |
| `运行记录.md` | 单文件全流程记录，含三态结论 |
