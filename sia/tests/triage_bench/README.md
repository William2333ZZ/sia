# 分诊基准数据说明

## 退役的题

`questions.json`、`questions-runstate.json`、`questions-runstate-2.json` 里的 14 条提问已退役，不再作为提问类分诊的考题（角色说明是照这 14 条的分析改的）。以后新的提问类基准数据（`questions*.json` 里除这三个文件以外的）其 `question` 不得与这 14 条重复，由 `test_triage_bench_retired.py` 核对。下一轮要换一批没照着改过的真实提问。

## 盲做要留档

以后每轮盲做，输入和原始答复都存进本目录的 `blind/`，让别人能复核归类：

- 输入：`blind/<报告文件名去掉 .md>-input.json`（原样存盲做子智能体拿到的输入）；
- 原始答复：`blind/<报告文件名去掉 .md>-answers.md`（子智能体的原始答复，不改写、不摘要）。

`docs/research/triage-bench-*.md` 里每份报告（`summary` 除外）都必须有这两个文件，由 `test_triage_bench_archive.py` 核对。此前已有的几份报告当时没留档，列在该测试的 `LEGACY` 里，不再增加；其中第二轮提问类报告写明“原始答复未留档，归类无法由第三方复核”。
