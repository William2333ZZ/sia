# Station 的要求分两层：通用的在 Station，Line 加的在 Line

状态：采用（#190，一并做 #185、#188）

## 背景

Station 被多条 Line 复用，但 review、implement 的 criteria 里带着只适用于默认 Line（改软件）的话
（“其余发现记进 followups”“用 amend 或向决定方提问”等），product-delivery 复用 review 时也显示、带上了这些话。

## 决定

- Station 的 `criteria` 只写通用层，任何 Line 复用都成立。
- Line 节点可写 `criteria`：只对这条 Line 成立的要求，只能写在引用了 Station 的智能体节点上，写错报 `DefinitionError`。
- 合起来的结果用 `definition.effective_criteria`（通用层在前、Line 加的在后，并标明来源）。`sia lines` 分两行显示；
  非默认 Line 的节点提示词带上合起来的合格标准。默认 Line 的角色说明（`ROLE_BRIEF`、审查提示词）不变，不另加。
- 默认 Line 专有的要求移到 `workflow.DEFAULT_REVIEW_CRITERIA` / `DEFAULT_WORK_CRITERIA`，写在默认定义的节点上。
- 顺带：`role.load` 接住坏编码；默认 Line 缺动手方节点时明说原因；after 各站“拿到什么”只在 `definition.after_flow` 算一份，
  `parse` 和 `sia lines` 共用。
