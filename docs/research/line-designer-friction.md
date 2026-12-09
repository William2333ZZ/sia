# Line designer 摩擦记录：只用数据新建“硬件方案”领域

工作项 #230 的研究记录。术语见 [GLOSSARY.md](../../GLOSSARY.md)，做法依据 [line-designer.md](../line-designer.md)。

## 结论

**不改引擎做成了。** 新增的全是数据和测试，引擎代码（`sia/workflow.py`、`definition.py`、`orchestrate.py`、`lines.py`、`domain.py`、`linedesign.py` 等）零改动：

- 新增：`sia/domains/hardware-design.json`（领域“硬件方案”）、`sia/definitions/hardware-review.json`（Line“硬件方案评审”）、`sia/definitions/hardware-review.roles.json`（四个角色）、`sia/tests/test_hardware_line.py`、本文件。
- 修改：`sia/tests/test_lines.py` 一行（它把 Station 被哪些 Line 用到写死了，新增 Line 后要跟着改；不是引擎）。

四站全部复用库里现有的 Station（requirement-clarify、solution-design、review、delivery-summary），没有新增 Station：硬件方案的特有要求都能用“这条 Line 加的要求”（`criteria`）表达。路径走通：假 Agent 历史下，通过、退回一次再通过、超过上限不通过收尾，`sia lines` 把它归在“硬件方案”领域下。

但走通靠的是读代码和抄 `product-delivery`，不是照 `line-designer.md`。下面是卡点。

## 一、照说明做不下去 / 说明与实际不符

| # | 现象 | 建议 |
| --- | --- | --- |
| 1 | `sia lines check` 对一份运行时完全能用的定义报 5 个问题：不认顶层 `deliverable`（“运行时会被悄悄忽略”——其实 `definition.parse` 认它并用它），并要求同目录有角色文件时每站写 `brief`（而运行时已按 `role` 从角色文件取提示词，见 `second-line.md`）。现成的 `product-delivery.json` 同样过不了 `check`。 | 让 `linedesign` 的认识的键与 `definition.parse` 同源；有角色文件且站有 `role` 时不再要求 `brief`。 |
| 2 | `line-designer.md` 完全没讲“新领域”：领域文件放哪、字段是什么（数据领域只有 `name` 和 `lines`，不带 `brief`，提示词由角色文件或节点 `brief` 提供）、Line 键怎么登记。只能读 `sia/domain.py` 和 `experiment-analysis` 的例子。 | 说明加一节“新增一个领域”，附可抄的 `domains/*.json`。 |
| 3 | 说明没讲 `deliverable`（尾节点产物才是 Deliverable）和 `role`（节点上覆盖 Station 的 Agent 角色）。`review` 站的库角色是“把关方”，要用领域自己的“独立评审”必须在节点上写 `role`，这只能从 `product-delivery.json` 学到。 | 说明补这两个字段，并讲清角色文件与 Station 库角色的关系。 |
| 4 | 说明说“能用的定义整段抄进 .json”，但角色文件示例一个也没有，也没讲角色文件字段（`name/description/artifacts/prompt`）、命名约定（`<名>.roles.json`）。 | 加一个最小角色文件示例。 |
| 5 | `sia lines check` 只检查单个文件，不检查“它是否被某个领域登记”“领域里的 Line 键是否对得上文件”。登记错了要到跑 `--domain` 才发现。 | `check` 接受领域文件，或加 `sia lines check --domain <名>`。 |
| 6 | `test_lines.py` 把 `review` 被哪些 Line 用到写死成列表：任何人新增一条 Line 都会撞它，说明里没提醒。 | 测试改成不依赖全集，或在说明里写明新增 Line 要同步哪些测试。 |

## 二、必须读代码才知道

- `deliverable` 必须指向尾节点产出的节点 id（`definition.parse` 校验），不是产物名。
- 节点 `role` 与角色文件按名字对应；缺角色要到入口才报错（`check_roles_wired`）。
- `criteria` 写在 `review` 节点上，是追加到 Station 通用要求之后，并会进入评审提示词——靠 `definition.effective_criteria` 才确认；说明只举了 `solution-design` 的例子。
- 评审判定靠 `verdict` 字段，产物 `review` 另写，两者缺一都会被催（`workflow` 的空转逻辑）；假 Agent 历史要同时给，说明里没有。
- 假 Agent 历史的写法只能从 `sia/tests/test_second_line.py` 的 `replay` 学。

## 三、想表达但格式不支持

| # | 想表达 | 现象 | 建议 |
| --- | --- | --- | --- |
| 1 | 一站两个 Agent 并行（如“电路方案”和“结构/散热方案”各一人，再合并）。 | 一个节点只能 `needs` 前站、一个 `role`；没有并行、合并的写法。硬件方案现在只能由“方案设计”一个角色包办全部专业。 | 节点支持 `parallel` 或同 `needs` 的兄弟节点并行并汇合（引擎改动）。 |
| 2 | 要人签字（预算、关键器件的采购批准）。 | 没有“人工确认”类节点；只有向决定方提问的通道，且不属于 Line 定义。 | 加人工确认节点类型，写明谁签、签什么、不签怎么办。 |
| 3 | 要外部工具（BOM 价格/库存查询、供应商 API、仿真、功耗估算）。 | Station 的 `environment.tools` 只是说明，不能由 Line 单独放开；评审说“器件是否可采购”只能靠 Agent 自己的知识，无法核实。 | Line 可对 Station 追加工具声明，并由内核按站落实（与 `second-line.md` 第 3.4 项同类）。 |
| 4 | 评审按专业分项打分、阻断/建议分级。 | `verdict` 只有通过/不通过。 | 先不改，靠评审报告正文分级。 |
| 5 | Deliverable 含多份文件（方案、器件清单分开）。 | 一条 Line 只有一个 Deliverable，一份 Markdown；现在把方案摘要和器件清单放进同一份 `delivery.md`。 | Deliverable 允许多份命名文件。 |
| 6 | 领域自己的“做成”标准（如必须附 BOM）。 | 只能写进每站的 `criteria` 或节点 `brief` 文字，没有机检。 | 暂不处理。 |

## 合成的后续单（最多一张）

> **标题：让 Line designer 的说明和 `sia lines check` 跟上运行时（新领域、deliverable、role、brief）**
>
> 背景：#230 不改引擎做出了“硬件方案”领域和 Line，但 `sia lines check` 与运行时不一致，且 `line-designer.md` 缺“新增领域”“deliverable”“role”“角色文件”的写法。
>
> 要什么：① `check` 认 `deliverable`，并在有角色文件且站有 `role` 时不再要求 `brief`（`product-delivery.json` 与 `hardware-review.json` 都应通过 `check`）；② `check` 能检查领域登记；③ `line-designer.md` 补上述各节和可抄的例子；④ 去掉 `test_lines.py` 对 Line 全集的写死。
>
> 并行站、人工签字、外部工具三项属于引擎能力，另议，不在这张单里。
