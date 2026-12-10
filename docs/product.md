# SIA 是什么、怎么用

这一页写给用 SIA 的人，分两类读者：只想交代一件事、等结果的 Requester；想自己设计工作流程的 Line designer。
最后一节如实说“现在做到哪了”。凡是还没有接上实际运行的，都不会写成“可以”。
词的含义以 [GLOSSARY.md](../GLOSSARY.md) 为准。

## 一、给 Requester：SIA 能替我做什么

SIA 是一个由多个 Agent 协作组成的部门（Agency）。你把一件事交给它，它按一条 Line 做完，把 Deliverable 交到你手里。
你不需要懂技术，也不需要替它做技术决定。

### 怎样提一个需求

你提的需求叫 Order。你只需要用自己的话说清：想要什么、不要什么、怎样算做成。

- 设想中的方式：你说一句话，Intake 这一站把它整理成一份 Order，复述给你确认，确认后才开工。这一步现在还没有接上，见最后一节。
- 现在实际的方式：需求由决定方（SIA 之外负责提出和批准改什么的一方）写成工作项交给 SIA。整理好的 Order 要有哪些内容，见 [docs/order-format.md](order-format.md)。

### 过程中会问我什么、不会问我什么

会问：只问会改变交付结果的事，一次一个。例如“要不要包含某一项”“做到什么样算合格”。
不会问：怎么做。技术方案、用什么工具、怎么拆步骤，都由 SIA 自己决定，不经你批准。能自己查到的事实也不会来问你。
需求里有两句话互相矛盾或读不准时，会先问你，而不是自己改写。

### 怎样看进展

`sia board` 输出一页看板；`sia versions` 列出 SIA 换过的每一个版本，写明改了什么、什么时候换上、花了多少钱。
注意：看板现在用的是示例数据，还不是真实的 Order 进展。

### 怎样验收 Deliverable

Line 正常做完时，结束的说明后面会附上 Deliverable 的全文。你用它、读它，看是否满足当初说的“怎样算做成”。
验收由你来判断；中途的技术材料（方案、审查记录）只是支撑，不要求你读。

### 出了问题会怎样告诉我

- 审查没通过：退回前面的某一站重做；退回次数有上限，超过就按不通过收尾，并写明具体问题。
- 到了钱或时间的上限：自动停下。但上限可能被一次调用超出（子智能体的花费在一轮之内拦不住，见 [ADR-0012](adr/0012-orchestration-trusts-the-instances-kernel-holds-the-bottom-lines.md)），超出的部分会照实记账并停下；设上限时请留出余量。
- 新的版本没通过检查：不会换上，原来的版本原样保留。
- 每换上一个新版本，会交给决定方一份大白话的变更说明：改了什么、为什么、证据是什么。

## 二、给 Line designer：它由什么组成

### 各部分是什么

- **Agency**：整个部门，即 SIA 本身。ADR-0027 之后，一个 Kernel 可带多个 Agency，每个改进对象各是一个；这是决定方的扩展，用户还没有对“项目也叫 Agency”表态。席位（seat）与“产线”的叫法见 [GLOSSARY.md](../GLOSSARY.md)。
- **Line**：接收一个 Order、产出一个 Deliverable 的一条流水线，由若干 Station 用 Workflow 连成。
- **Station**：可复用的一站，说明职责和合格标准、环境、有几个 Agent、需要什么输入和输出。有的 Station 只跑程序，Agent 数为零。
- **Workflow**：规定 Station 的先后顺序，某一站没通过时退回哪一站，最多退几次。
- **Agent**：在 Station 上干活的智能体，例如 Claude Code 或 Codex。
- **Kernel**：所有 Line 共用的底座。给每个 Station 隔离的环境，管排队、记录和额度，支持退回。Line 无权修改它。

一个 Order 在一条 Line 上走一遍，叫一个 Run；同时能跑几个 Run 由席位数定（Capacity 是某一家套餐的额度）。

### 文字示意

```text
Agency
 ├─ Kernel（底座，Line 改不了）
 └─ Line（按 Workflow 连接）
      Order ──> Station ──> Station ──> Station ──> Deliverable
                  │            │ 审查不通过
                  │            └──────────> 退回前面某一站（有次数上限）
                  └─ Agent（一个或多个，也可以没有）+ 它的工作环境
```

### 一条 Line 长什么样：product-delivery

下面是 `sia lines product-delivery` 的实际输出（节选），一共 4 站：

```text
第 1 站：requirement-clarify
  干什么：把需求定成可检查的要求。
  拿到什么：需求　交出什么：需求定稿
第 2 站：solution-design
  干什么：按已定型的需求写出方案文档。
  拿到什么：需求定稿　交出什么：成果
第 3 站：review
  干什么：独立审查上游交来的成果，找出不该通过的理由。
  拿到什么：成果　交出什么：成果、审查结论
  不通过：退回“solution-design”，最多退 2 次。
第 4 站：delivery-summary
  干什么：核对上游成果和审查结论，汇总实际完成的内容。
  拿到什么：成果、审查结论　交出什么：交付汇总
```

这条 Line 的 Deliverable 是最后一站交出的交付汇总。定义文件是 [sia/definitions/product-delivery.json](../sia/definitions/product-delivery.json)。
`sia lines` 列出全部现有的 Line 和 Station 库。

### 怎样设计一条新 Line

读 [docs/line-designer.md](line-designer.md)。简要流程：

1. `sia lines new my-line` 生成起步文件；
2. 从 Station 库挑站、排顺序、定谁审查和退回到哪里；
3. `sia lines check my-line.json` 检查，不能用时每个问题一条，写明怎么改。

检查通过只说明定义本身没毛病；放进实际使用的 Line 要决定方点头。

### Kernel 替我保证什么

- 审查者和作者不同席：写改动的 Station 和审查的 Station 是两站、两个 Agent；审查的人只拿到一份干净的副本，看不到作者的计划和自我说明。
- 每个 Run 有上限：每一轮和累计可花的钱与时间有上限，到了自动停下（一次调用可能超出上限，超出部分照实记账，设上限时留出余量）；退回重做的次数也有上限。
- 能叫停：人随时可以让一切停下。
- 能回退：新版本必须先在运行中的版本之外验证通过才替换；换坏了可以退回原来的版本。
- Agent 碰不到我的凭据：**现在做不到**。第一版的决定（见 [ADR-0010](adr/0010-instances-may-hold-user-credentials-in-first-version.md)）是让 Agent 直接用本机已有的登录；设计好的隔离通道（见 [ADR-0009](adr/0009-github-access-through-a-kernel-broker.md)）还没有启用。所以眼下请不要把不愿让 Agent 用的凭据放在运行它的机器上。

## 三、现在做到哪了

### 已经能用

- 改进 SIA 自身的那条默认 Line：动手、交审、审查，通过后由 Kernel 检查并换上新版本；有资源上限、能叫停、验证不过保留旧版本。
- `sia lines`：用大白话列出现有的 Line 和 Station 库，只读。
- `sia versions`：列出换过的每一个版本。

### 做了但还没接上实际运行

- Intake：这一站和示例 Line `intake-order` 已经写好，但还没接进默认 Line，Requester 现在不能一句话提需求。
- product-delivery：定义和角色说明齐了，但真实入口下还用不了。
- `sia lines new`、`sia lines check`：代码和测试有了，真实入口下还用不了。
- `sia board`：页面有了，但只显示示例数据，不是真实进展。
- Order 的格式和“能不能派”的判断（只判断，不派单）：只能作为 Python 函数调用（`sia.order.judge`），真实入口里没有命令或编排调用它，见 [docs/order-format.md](order-format.md)。
- Agent 与凭据的隔离通道：设计有了，没有启用。

### 还没做

- Requester 的前台：提需求、答问题、看真实进度、验收 Deliverable 的统一入口。
- 把 Order 真正派出去：现在只有判断，没有收件和答复的通道。
- 给外人交付软件的 Line：除了改进 SIA 自身的默认 Line，没有已经跑起来的。
- 让 Agent 碰不到凭据。
