# ADR-1005：默认 Line 的动手方、把关方两站用上 pstack 的做法

工作项 #725。Kernel 从 seed-launch-45 起给每个 Claude Code 实例加载 pstack 0.15.51（ADR-0006“技能副本”一节）。这里记 SIA 这边怎么用、为什么这样用。只动默认 Line 的两站；别的 Line、Line 包、Station 库不动。

## 读到的事实

- pstack 的 60 个技能里，59 个标了 `disable-model-invocation: true`，只有 `setup-pstack` 没标。这次用到的 `poteto-mode`、`interrogate`、`tdd` 都标了：实例用 Skill 工具调不了它们。pstack 自己的 Claude Code 对照表（`docs/harness/claude-code.md`）给的办法也是“用 Read 读 `<pstack>/skills/<名字>/SKILL.md` 照着做”。
- `tdd`：改实现之前先有一条因为这个毛病而失败的测试，跑一次确认失败且原因对，再修，再跑确认通过；写不出便宜的测试时改用最接近的可执行检查；汇报时给出修之前失败、修之后通过的证据。
- `poteto-mode` 的 bug-fix 做法：先复现，找到最先出错的地方，只做证据支持的最小改动，在同一处验证；答复里原样贴出先失败后通过的输出。它还要求“失败的复现先提交、修复后提交”。
- `interrogate`：让几个对手去弄坏一次改动，每条发现都要有实际跑出来的输出（命令、打印的输出、应该是什么），没跑过的不报；报之前重跑每条发现；没有发现是正常结果。它的分头审建在 `arena` 上：三家模型各开一个 worktree。
- `agents/poteto-agent.md` 的 `model` 写的是 Cursor 的模型名；没给路径时它会去 `~/.cursor/plugins` 找技能文件，实例的沙箱里没有这个目录。

## 决定

1. **怎么认修毛病的单**：带 `bug` 标签，或正文里单独一行“类型：修毛病”或“Type: fix”（大小写不论）。两种都认，是因为标签由决定方打，正文那一行拆任务单的人自己就能写。
2. **动手方**（只对修毛病的单）：提示里加一段“先失败后通过”的做法，交给把关方时在 `.sia/result.json` 里带上 `"repro": {"check", "before", "after"}`：检查命令、修之前失败的输出、修之后通过的输出。
3. **把关方**（默认 Line 的每一次审查）：提示里加一段 interrogate 的做法：动手去弄坏改动；每条发现（不通过的理由和 followups 都算）都要有命令和实际输出，没跑过的不报；报之前重跑。
4. **修毛病的单的审查**：把关方的提示里附上动手方交回的那两段输出（当材料，要在基线和 HEAD 上重跑核对），判通过时贴进变更说明。交回里缺任何一段，提示里写明缺什么、要判 fail；把关方仍写了 pass 的，编排把这次通过改记成不通过，退回动手方，计入退回次数。
5. **标了 `disable-model-invocation` 的技能怎么用：让实例读技能文件照着做，不用斜杠命令。** 做法的要点直接写进站的提示，技能文件作为原文指给实例。不用斜杠命令的理由：
   - 一条提示只有开头能放一个斜杠命令。把关方审查轮的开头已经是 `/mattpocock-skills:code-review`，内核只认这样开头的审查轮，放不下第二个。
   - 实例请求技能要过内核的分工表（`SKILL_ROLES`），表里只有 mattpocock-skills 的技能；加 pstack 的技能要改内核，不在这张单内。
   - Codex、OpenCode 的实例收到的是同一份提示（ADR-0017），内核的适配只转换 `/mattpocock-skills:` 开头的斜杠命令；`/pstack:` 开头的提示到了它们那里是一行看不懂的字。
   - interrogate 原样执行要开三家模型和 worktree，一个把关方实例做不了；SIA 只取它的三条规矩，由把关方自己做。
6. **技能文件的路径**：pstack 副本的绝对路径随 Kernel 版本变，SIA 的编排拿不到，所以提示里不写死。提示告诉实例怎么推出来：它和 mattpocock-skills 的副本在同一个 `vendor` 目录下，技能启动时打印的“Base directory for this skill”形如 `…/vendor/mattpocock-skills/skills/…`，取 `/vendor/` 之前的部分接上 `/vendor/pstack`。推不出就不找，按提示里写的要点做。
7. **子智能体**：为这件事派子智能体时，`subagent_type` 写 `general-purpose`，`model` 明写 `opus`（pstack 给写代码和判断这类角色的默认是 Opus，按对照表写成 Agent 工具认的值），交代里写上技能文件的绝对路径；不用 `pstack:poteto-agent`，这样它文件里的 Cursor 模型名和 `~/.cursor/plugins` 都用不到。

## 没照搬的地方

- **提交顺序不算证据。** 审查副本里动手方的提交被压成一个（教训第 5 条），“失败的检查先提交”把关方看不到。证据改为交回的两段输出，加上把关方在基线上重跑。
- **Codex、OpenCode 的站。** 任务单要求它们保持现状。SIA 的编排不知道一站跑的是哪种程序（内核按工位配程序，不告诉编排），所以做不到“给 Claude Code 一份提示、给它们另一份”。现在的做法：做法的要点对谁都一样（修毛病的单缺两段输出就不放行，这条门槛不分程序）；读 pstack 文件、推路径那几句写明“加载了 pstack 的实例才有，没加载的不用找”。要让这两种程序的提示逐字不变，得由内核把程序种类告诉编排，要改内核。

## 测试

`sia/tests/test_pstack_default_line.py`，其中 `test_whole_bugfix_run_through_the_real_entry` 经真实入口把一张修毛病的单从头走到尾。

新的提示要等这一版换上才生效，所以真实 Run 里的效果只能在换上之后看：第一张修毛病的单的变更说明里，应当有动手方交回的那两段输出。
