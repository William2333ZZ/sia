# 第二条 Line 真的跑起来：product-delivery 缺什么

工作项 #199 的研究记录。术语见 [GLOSSARY.md](../../GLOSSARY.md)。目标：一个 Run 按 [product-delivery](../../sia/definitions/product-delivery.json)（需求定型 → 方案设计 → 独立评审 → 交付汇总）走，而不是按默认 Line（改 SIA 自己）走。

方法：读 `sia/` 里的 Line 定义、Station 库、运行入口（`sia/orchestrate.py`）和 `sia/workflow.py` 的决定逻辑，再用假智能体历史把四站逐轮跑一遍（[test_second_line.py](../../sia/tests/test_second_line.py)）。**内核（`kernel/`）的代码不在这个仓库里、实现区读不到**，所以右栏只写“要什么、为什么”，其中对内核现状的说法来自 `sia/workflow.py` 注释里对内核的描述，没有逐条核实，要内核方确认。

## 1. 开工前查到的缺口

| 现象 | 原因 |
| --- | --- |
| 评审、交付汇总等站的说明只有“你的角色：独立评审。” | `product-delivery.roles.json` 的四个角色早已写全，但 `workflow._enter` 没读它；入口还特意拒绝跑它（`check_roles_wired`）。 |
| 评审站空转（一轮轮不写判定）永远不收尾 | 等判定的分支先于“连续空转”判断，每轮都再催一次。默认 Line 不走这条路，所以没人发现。 |
| 评审站自己报 `give_up` 被当成“还在等判定”继续催 | 同一分支先于放弃处理。 |
| Deliverable 写在哪里、什么样没有约定 | 尾节点的产物只在历史里，Run 结束时不带出去。 |

## 2. SIA 自己能做的（本项已做）

- 角色接入：没写 `brief` 的节点按 `role` 取同名角色文件里的提示词；每站说明 = 角色定义 + 数据规则 + Station 通用要求 + Line 加的要求 + 上游产物。角色文件缺角色在入口报错（`definition.check_roles_wired`）。
- 评审站空转到 `MAX_IDLE_TURNS` 轮、或放弃，都正常按不通过收尾。
- Deliverable 约定（见 `sia/definition.py` 的格式说明）：尾节点声明的产物就是 Deliverable，一份 Markdown，写到工作区同名文档（`delivery.md`）并在 `.sia/result.json` 的 `artifacts` 里交出；正常做完时附在结束摘要后。中间产物不算。
- 端到端测试：一份 Order 走完四站；评审不通过退回方案设计再通过；超过退回上限按不通过结束；某站空转、放弃都能结束。默认 Line 的特征表（`decide_golden`）没变。

## 3. 必须内核配合的（要什么、为什么）

1. **一个 Order 怎样指定走哪条 Line。** 现在入口认命令行 `--definition <文件>` 或消息里的 `definition` 对象，但哪份定义对应哪个 Order 是谁决定的、Order 里有没有“选了哪条 Line”的字段，SIA 看不到。要：Order（含 Intake 选的 Line 和理由，见 [order-intake.md](order-intake.md)）带 Line 名，内核按名找 `sia/definitions/<名>.json` 并带上同名角色文件，没有这条 Line 就拒收并说明。为什么：否则第二条 Line 只能靠人手工传参数跑。
2. **Deliverable 不是“候选版本”时，检查和交付怎么办。** 默认 Line 的内核规则围绕候选版本：实现区有改动必须经把关方在审查副本上审过，换上前跑全部测试、防砖化检查。product-delivery 没有 `after`、没有代码改动，交出的是一份文档。要：内核认“Line 的 Deliverable 是文档”这种情形——Run 做完不需要审查副本和换版；把尾节点产物（`delivery`）取出保存、转给 Requester；评审是否通过由 Line 内的评审站判定（它的不通过已让 Run 以不通过结束）。为什么：不然这类 Run 要么被当成“没有改动”，要么被强行套换版检查。
3. **每条 Line 的 Capacity。** 术语表里 Capacity 4/2 挂在两组 Agent 上，不挂在 Line 定义上。要：Line 的定义（或内核侧配置）能写自己的 Capacity，内核按 Line 排队、满员时等待。为什么：文档类 Run 的开销、并发和改 SIA 自己的 Run 不同，混在一个池子里会互相挤占。
4. **Station 的环境。** 站定义写的 `environment`（读写“工作区文档”、不带仓库、无工具）要内核按站落实：给文档型 Run 一个不含 SIA 仓库的工作区，限制可读写范围。为什么：现在站定义里的 `environment` 只是说明，SIA 侧不能执行它。
5. **角色与技能的分工表。** 内核里有一份 `SKILL_ROLES`（只认 implementer、reviewer），product-delivery 的四个角色目前不请求技能，所以不受影响；以后任何一个新角色要用技能，都要内核同步。要：分工表能读各 Line 的角色文件，不再是内核里写死的一份。
6. **向 Requester 提问和验收。** 现有提问通道是问决定方。文档型 Run 的澄清（需求定型站“待确认项”）和 Deliverable 验收应该能问 Requester。要：提问通道能指明对象是 Requester，并能把 Deliverable 交给 Requester 确认。

## 4. 后续单（内核变更申请）

> **标题：内核变更申请：让内核能运行 product-delivery 这类“交付一份文档”的 Line**
>
> 背景：#199 已把 SIA 自己能做的做完（角色接入、端到端假智能体测试、Deliverable 约定），详见 `docs/research/second-line.md`。下面只写要内核做什么，做法由内核方定。
>
> 要什么：
> 1. Order 能指定 Line 名；内核按名取 `sia/definitions/<名>.json` 和同名角色文件，不存在就拒收并说明。
> 2. 支持“Deliverable 是文档”的 Run：不要求审查副本和换版；取出尾节点产物保存并转给 Requester；Line 内评审不通过时 Run 以不通过结束，不换上、不交付。
> 3. Capacity 按 Line 配置，按 Line 排队。
> 4. 按站定义的 `environment` 给文档型 Run 无仓库的工作区和读写范围。
> 5. 技能分工表读各 Line 的角色文件。
> 6. 提问通道可指向 Requester，并能把 Deliverable 交给 Requester 验收。
>
> 怎么算做成：一份 Order 指定 product-delivery，内核在不碰默认 Line 的前提下把它从头跑到 Deliverable 交到 Requester 手里；默认 Line 的行为和记录不变。
