# 搭一条自己的 Line

写给要在 SIA 上给自己的项目搭 Line（产线）的 Agent。读完照做，应该能走到“Order 经过我的 Line、通过检查、合并进项目”。

这份说明里的每条命令、配置项、校验规则都对过代码。少数没法对的地方标了“未核对”。
例子里尖括号是占位符：`<repo>` 是 SIA 代码目录，`<home>` 是 SIA 主目录，`<pkg>` 是放 Line 包的目录。
命令统一写成 `sia …`，实际是 `python3 <repo>/bin/sia --home <home> …`。

词汇：Agency、Line、Station、Workflow、Agent、Kernel、Order、Deliverable、Run、Capacity，含义见 [operator-guide.zh.md](operator-guide.zh.md)。
Kernel 只认两个沙箱身份：动手方 `implementer`（能写实现区）和把关方 `reviewer`（只能写把关区）。

## 目录

1. 要不要自己的 Line
2. Line 包的样子
3. `definition.json`
4. `definition.roles.json`
5. `stations/*.json`
6. `tools/` 和 `console.json`
7. 什么样的包会被拒
8. 怎样写好一站的提示词
9. 检查命令：真正的质量闸
10. 登记项目和检查命令
11. 装包和更新包
12. 写 Order
13. 运行和观察
14. 配置参考
15. 更新一个在跑的部署
16. 出了问题怎么查
17. 清单

## 1. 要不要自己的 Line

不装 Line 包时，项目的 Run 走默认 Line：动手方实现 → 把关方审查 → Kernel 跑项目登记的检查命令 → 合并。
普通的“改代码、跑测试”项目用默认 Line 就够，只要登记项目和检查命令（第 10 节），不用写包。

下面的情况才写自己的 Line 包：

- 要在实现之前加站（先分析、先写对照表、先定方案），并让后面的站拿到它的产物；
- 每一站要有专门的提示词和合格标准，而不是通用的“实现”“审查”；
- 审查要对照一份 Line 自己规定的材料（对照表、清单）；
- 要带自己的脚本给 Agent 和检查命令共用。

Line 包能定的：站、顺序、退回哪一站、退几次、提示词、合格标准、脚本、控制台上站的名字和颜色。
Line 包不能定的：时长和词元上限、沙箱里看得到什么、给不给网、哪条命令当检查命令、哪个项目用哪条 Line。这些在内核配置里，包里写了 Kernel 也不看。

一个主目录里可以装好几条 Line，每个项目在自己的登记里写走哪一条（`sia project line <项目名> <Line>`，或接项目时 `--line`，第 10 节）。配置里的 `"line": "<名字>"` 是默认：没写自己 Line 的项目的 Run 走它；两样都没写就走默认 Line。SIA 改自己的 Run 不受影响。

## 2. Line 包的样子

```text
<pkg>/
  line/
    definition.json         必需。站、顺序、退回
    definition.roles.json   角色的提示词（文件名固定：定义文件名去掉 .json 加 .roles.json）
    stations/*.json         这条 Line 自己的 Station
    tools/*                 脚本。Agent 和检查命令都能读，不能改
    console.json            控制台上站的名字和颜色（只有控制台读它）
```

`sia line install <pkg>` 只抄 `<pkg>/line/` 这一个目录。`line/` 以外放什么都行（测试、部署脚本、说明），Kernel 不看。

每次 Run 开工时，Kernel 把当时装着的那一份放进现场的 `line/`。Agent 的工作目录是现场下面的 `impl/`（动手方）或 `review/`（把关方），
所以在 Agent 和检查命令眼里，包里的脚本都在 `../line/tools/` 下。

下面用一个最小的例子贯穿全文（“一次做一个页面”），它能通过加载。真实的例子是安卓转鸿蒙那条 Line：
分析（写对照表）→ 转译（写代码并自己跑检查）→ 审查副本闸门 → 审查（拿对照表逐条对源码）。

## 3. `definition.json`

```json
{
  "name": "page-port",
  "purpose": "一次做一个页面：先写清单，再照清单实现，最后对照清单审查。",
  "nodes": [
    {"id": "plan", "kind": "agent", "station": "page-plan", "role": "计划", "seat": "implementer",
     "produces": ["analysis"]},
    {"id": "build", "kind": "agent", "station": "page-build", "role": "实现", "seat": "implementer",
     "needs": ["plan"], "produces": ["work_product"],
     "criteria": ["清单里标了“做”的每一条都有代码"]},
    {"id": "review-copy", "kind": "gate", "op": "review_copy", "role": "implementer", "needs": ["build"]},
    {"id": "review", "kind": "agent", "station": "page-review", "role": "审查", "seat": "reviewer",
     "needs": ["review-copy"], "reject_to": "build", "max_reworks": 2}
  ]
}
```

### 顶层的键

只认这几个，多一个就拒绝（写错成 `afterr` 之类也拒绝）：

| 键 | 类型 | 意思 |
|---|---|---|
| `name` | 字符串 | Line 的名字。必须是小写字母、数字、连字符，字母或数字开头，最长 40；`sia line install` 和配置里的 `"line"` 都按它认 |
| `purpose` | 字符串，可省 | 一句话说这条 Line 干什么 |
| `nodes` | 非空列表 | 每一站一个节点，见下 |
| `after` | 字符串列表，可省 | 节点做完后由 Kernel 做的 Station 名（`runner` 必须是 `kernel`）。项目的 Run 里，检查和合并本来就由 Kernel 按项目登记的命令做，真实的包没写它；写了对项目 Run 有什么影响未核对，建议不写 |
| `wrapup` | 对象，可省 | 收尾：`{"node": 节点id, "role": 角色, "requests": [...], "skills": [...]}`。`requests` 只能取 `skill`、`file_issue`、`suggest_label` |
| `deliverable` | 字符串，可省 | 指名一个声明了 `produces` 的尾节点，它的产物全文会附在结束摘要后面。只适合“Deliverable 是一份文档”的 Line |
| `说明` | 任意，可省 | 给人看的备注 |

### 节点的字段

`kind` 是 `agent`（Agent 做的一站）或 `gate`（闸门，让 Kernel 做一个操作）。

`agent` 节点只认这些字段：

| 字段 | 意思和规则 |
|---|---|
| `id` | 必需，不重复。小写字母或数字开头，可含连字符，最长 40。不能是 `work`、`fix`、`amend`、`submit-spec`、`submit-tickets`、`open-pr`、`wrapup-followup`、`wrapup-op`，也不能以 `wrapup-`、`skill-` 开头。Kernel 的记录和控制台里，这一站就叫这个 `id` |
| `station` | 引用哪个 Station。先找包里的 `stations/`，再找 SIA 自带的；同名用包里的。引用不存在的、或 `runner` 是 `kernel` 的，拒绝 |
| `role` | 角色名，用来从 `definition.roles.json` 取提示词。不写就取 Station 里 Agent 的角色。没写 `station` 也没写 `role` 的拒绝 |
| `seat` | 沙箱身份，只能是 `implementer` 或 `reviewer`。不写时这样推：`role` 本身就是这两个之一就用它；否则引用审查类 Station 的是 `reviewer`，其余是 `implementer`。建议都写明 |
| `needs` | 排在谁后面：节点 `id` 的列表。不写就是第一站。必须存在，不能成环 |
| `produces` | 这一站交出的产物名列表（自己起名，不能重复）。Agent 做完时要在 `.sia/result.json` 写 `{"artifacts": {"名字": "内容"}}`，给全才算做完；内容会原样写进下游站的提示词。所以让 Agent 只交文件路径，不交全文。没写 `produces` 的站，Agent 写 `{"done": "一句话"}` 表示做完 |
| `criteria` | 这条 Line 在这一站上加的合格标准（非空字符串列表）。只能写在引用了 `station` 的节点上。提示词里先列 Station 自己的，再列这里的 |
| `brief` | 另加的一段说明（字符串）。写了会接在角色提示词后面。包里有角色文件时，没写 `brief` 的节点必须能在里面找到它的角色 |
| `reject_to` | 审不过退回哪一站：必须是它的严格上游（沿 `needs` 往前能走到），不能是自己 |
| `max_reworks` | 最多退几次，整数，至少 1。超过就按不通过收尾 |

`gate` 节点只认 `id`、`kind`、`role`、`needs`、`op`、`params`。`op` 只有两种：

- `review_copy`：没有参数。让 Kernel 把实现区此刻的内容做成审查副本交给把关方。**审查站前面必须有它。**
  加载时不查这一条，但合并前 Kernel 会核对“要合并的这一份是不是把关方最后拿到的审查副本”，对不上就拒绝交付。
- `open_pr`：参数正好是 `title` 和 `body`，各写成 `"节点id.产物名"`（或它们的列表），来源必须是闸门上游节点声明过的产物。

### 关于审查站

审查站指引用了审查类 Station（Station 里 `"reviews": true`）的 `agent` 节点。认的是 Station 的 `reviews`，不看节点叫什么名字。

- 包里的每个审查站都**必须**写 `reject_to` 和 `max_reworks`，缺了整个包在入口被拒。
- 只有审查站能写这两样；写在别的节点上也拒绝。
- 审的和做的不能是同一个 Station（它的上一站、它的 `reject_to` 目标都不能和它引用同一个 Station）。
- 审查站的 Agent 在 `.sia/result.json` 写 `{"verdict": "pass" 或 "fail", "report": "结论全文"}`。`fail` 时 `report` 原文交回 `reject_to` 那一站，那一站和它的下游重做。
- 审查站的提示词由 SIA 加上 `/mattpocock-skills:code-review` 开头；Kernel 只承认这样的审查轮里写的判定。这是自动的，不用你管，但不要在提示词里教把关方用别的方式交结论。

### 进出要对得上

每个 Station 声明 `inputs` 和 `outputs`（产物的“种类”名）。加载时检查：一站的每个 `input` 必须出现在它上游相邻那些站的 `outputs` 里；
闸门直接穿过；第一站只能要 `request`。例子里：`page-plan` 要 `request` 交 `analysis`，`page-build` 要 `analysis` 交 `work_product`，`page-review` 要 `work_product`。

## 4. `definition.roles.json`

```json
{
  "roles": [
    {"name": "计划", "prompt": "你为任务单指定的这一页写清单 docs/plan/<页>.md：每个功能一行，写明出处和落在哪个文件。拿不准的单列，不要猜。产物只交文件路径。"},
    {"name": "实现", "prompt": "照清单实现。写完自己运行 bash ../line/tools/check.sh，直到通过；不许为了通过去改检查脚本。正文末尾若有以【内核说明 开头的一段，先解决它。"},
    {"name": "审查", "prompt": "拿清单逐条对代码。漏功能、空实现、写死的假数据都不通过。没有跑过的检查如实写“没有验证”。"}
  ]
}
```

| 字段 | 规则 |
|---|---|
| `roles` | 非空列表 |
| `name` | 必需，不重复。节点的 `role` 按它取 |
| `prompt` | 必需，非空。这个角色的整段说明 |
| `description` | 可省，字符串，给人看 |
| `skills` | 可省，字符串列表。同一个技能不能出现在两个角色里。注意：按 Line 包走时，提示词里列的“可请求的技能”取自 SIA 自带的两个身份的名单，Kernel 也只按那张固定的分工表放行，这里写了不会多出技能 |
| `artifacts` | 可省，字符串列表，没有代码读它 |

多一个字段就拒绝。角色文件在而某个没写 `brief` 的节点找不到角色，包在入口被拒；没有角色文件时不报错，但 Agent 只拿到一个角色名，所以一定要带这个文件。

## 5. `stations/*.json`

一个文件一个 Station：

```json
{
  "name": "page-review",
  "purpose": "拿清单逐条审查实现。",
  "criteria": ["清单里每一条都核对过", "不通过时写明哪一行、为什么"],
  "runner": "agent",
  "reviews": true,
  "agents": [{"role": "审查", "skills": []}],
  "inputs": ["work_product"],
  "outputs": ["work_product", "verdict"]
}
```

| 字段 | 规则 |
|---|---|
| `name` | 必需，库里唯一。和 SIA 自带的站同名时用包里的 |
| `purpose` | 必需，非空 |
| `criteria` | 必需，非空字符串列表。这一站的通用合格标准，会写进提示词 |
| `runner` | `agent` 或 `kernel`。包里自己的站一般都是 `agent` |
| `reviews` | 布尔，可省，默认 `false`。写 `true` 就是审查类的站：节点必须带 `reject_to` / `max_reworks`，身份默认是 `reviewer` |
| `agents` | `runner` 是 `agent` 时恰好一个 `{"role": "角色名", "skills": [...]}`；`kernel` 时必须为空。`skills` 的作用同上一节的说明 |
| `inputs` / `outputs` | 必需，非空字符串列表。要原样往后传的东西，在 `outputs` 里再写一遍（审查站把 `work_product` 也写进 `outputs`） |
| `environment` | 可省，`{"reads": [...], "writes": [...], "tools": [...]}`。只是声明，没有东西按它执行 |

SIA 自带、可以直接引用的站：`implement`（要 `request`，交 `work_product`）、`review`（审查类；要 `work_product`）、
`requirement-clarify`、`solution-design`、`delivery-summary`、`intake`，以及由 Kernel 做的 `check`、`install`。

`stations/` 下所有 `*.json` 都会被读，任何一个读不了，整个包不能用（见第 16 节的 `._*` 文件）。

## 6. `tools/` 和 `console.json`

**`tools/`**：放脚本。目录下所有文件的相对路径会列进每一站的提示词（“`../line/tools/<文件>`”），Agent 可以运行它们，但改不了。
检查命令也从这里调脚本，这样“Agent 自己跑的检查”和“Kernel 最后跑的检查”是同一份。脚本只在沙箱里跑：Linux 上没有网络，`/tmp` 是空的。

**`console.json`**：只给只读控制台用，Kernel 不读。

```json
{
  "line": "page-port",
  "stations": [
    {"id": "plan", "label": "计划", "color": "#4fc3f7"},
    {"id": "build", "label": "实现", "color": "#ffb74d"},
    {"id": "review", "label": "审查", "color": "#ba68c8"},
    {"id": "device", "label": "真机", "color": "#e57373", "state": "blocked", "why": "没有设备"}
  ]
}
```

| 字段 | 意思 |
|---|---|
| `line` | Line 的名字 |
| `stations` | 对象列表。不是列表的话，控制台忽略整个文件并在警告里写明 |
| `id` | 必需，和 `definition.json` 里节点的 `id` 对上，时间线上那一段才有名字和颜色。闸门不用列 |
| `label` | 显示的名字；不写用 `id` |
| `color` | `#rgb` 或 `#rrggbb`；别的写法当没写，画成灰色 |
| `state` / `why` | `state` 写 `blocked` 的站画成发灰的虚线框，并显示 `why`。用来标“这一站还没有”（例如等设备） |

## 7. 什么样的包会被拒

两个时点，查的东西不一样。

**`sia line install` 时**（只查这些，定义写得对不对不查）：

- `<pkg>` 里没有 `line/` 目录，或它是符号链接；
- `line/` 里有符号链接或别的非普通文件；
- `line/` 总大小超过 5 MB；
- `line/definition.json` 读不出 `name`，或 `name` 不是小写字母、数字、连字符。

**每次 Run 开工、SIA 读包时**（有一条不过，这次 Run 就失败，不会改走默认 Line）：

- `definition.json` 读不了、不是合法 JSON；`name` 和配置里的 Line 名对不上；
- 顶层有不认识的键；`nodes` 为空；节点有不认识的字段；`kind`、`op` 不认识；
- 节点 `id` 重复、不合写法、撞了保留名；
- `needs` 指向不存在的节点、成环；
- 引用的 Station 不存在、或是 Kernel 做的站；进出对不上；
- `stations/` 里有读不了或不合格的文件（缺字段、多字段、类型不对、重名）；
- 审查站没写 `reject_to` / `max_reworks`；非审查站写了；`reject_to` 不在上游；审的和做的是同一个 Station；
- `seat` 不是两个身份之一；
- 没写 `brief` 的节点在角色文件里找不到角色，或角色文件本身不合格；
- `wrapup` 的 `role` 既不是沙箱身份也不是任何节点的角色。

所以**装之前自己先读一遍包**。`sia lines check` 用的是 SIA 自带的站库，不认包里的 `stations/`，也查不出“审查站没写 `reject_to`”，不要靠它。
可靠的办法是直接调加载代码（和运行时是同一段）。取出要用的那一版 SIA 的 `sia/` 目录，在它的上一级运行：

```bash
python3 -B -c '
import json, sys
from sia import linepackage
d = sys.argv[1]
name = json.load(open(d + "/definition.json", encoding="utf-8"))["name"]
p = linepackage.load({"project": {}, "line": {"name": name, "dir": d}})
print("能用：", [(n.id, n.seat or "gate") for n in p.defn.nodes], p.tools)
' <pkg 的绝对路径>/line
```

通过就打印每一站和它的身份；不通过抛 `DefinitionError`，最后一行写着哪一站、什么问题。把这条放进包自己的测试里。

## 8. 怎样写好一站的提示词

一站的 Agent 实际拿到的提示词，按顺序是：项目说明和通用规矩（SIA 加的）→ `../line/tools/` 下的脚本清单 → `你的角色：<role>` 加角色文件里的 `prompt` →
节点的 `brief` → 合格标准（Station 的 `criteria` 加节点的 `criteria`）→ Order 的正文 → 上游站的产物 → 被退回时的审查结论原文 → 怎样交结果。

写的时候：

- **一站只做一件事，写明交什么文件、放在哪。** 例子里计划站只写 `docs/plan/<页>.md`。下游站按固定路径去读，不靠上游“说了什么”。
- **产物只交路径。** `artifacts` 的内容会整段进下游的提示词；单条提示词超过 120000 字节就启动不了。
- **规定一个机器能查的格式。** 鸿蒙那条 Line 把对照表的表头写死成四列，“这次”一列只能写 做 / 不做，“落在”一列写 `相对路径#符号`。这样检查脚本才查得了。
- **把“不许”写具体。** “不许留 TODO”“不许写空的点击处理”“不许用写死的假数据顶替”比“保证质量”有用，而且前两条脚本能查。
- **让动手方自己先跑检查命令**，写明命令原文（`bash ../line/tools/check.sh`），并写明不许为了通过去改检查用到的东西。
- **告诉它怎么读 Kernel 的话。** 检查没过或合并冲突时，Kernel 把原因写在交回的说明里，以“【内核说明”开头。角色提示词里写一句“正文末尾若有以【内核说明 开头的一段，先解决它”。
- **审查站写“找不该通过的理由”**，并逐条列出什么算不通过；让它如实写“没有验证”，不许把没跑的检查写成通过。
- **不要在提示词里写路径以外的环境细节、密钥、地址。** 需要的路径由 Order 正文给，或由检查命令的环境变量给。
- 提示词管不住的事不要只靠提示词：能写成检查的写成检查（下一节）。

## 9. 检查命令：真正的质量闸

审查只是一道筛子：同一个模型审自己，会在同样的地方看走眼。**能不能合并，由 Kernel 在沙箱里跑的那一条检查命令说了算，只看退出码。**

- 时点：把关方通过之后、合并之前。查的是真要合并的那棵树（目标分支动过的话，是合并之后的树）。
- 在哪跑：一份专用副本里，身份是动手方，工作目录是项目根；包在 `../line/` 下。Linux 上没有网络。
- 时限：默认 600 秒，内核配置 `checks_timeout_seconds` 可改。超时按不通过，而且不交回动手方，直接失败。
- 没过：Kernel 把原因和输出的末尾交回动手方改，改完重新审查、重新检查；最多交回 2 次，再不过这次 Run 失败。
- 命令登记在内核配置里，只有决定方能改；Agent 改不了“跑哪条命令”。但命令调用的脚本如果在项目仓库里，Agent 改得了，所以**把检查脚本放在 Line 包的 `tools/` 里**（现场里只读）。

### 检查要查什么

只跑编译或测试不够：空的实现也编得过。检查必须让“什么都没做”和“做了一半”过不去。

鸿蒙那条 Line 的 `tools/check.sh` 分两步：先跑 `tools/check_table.py` 查对照表，再把工程拷到临时目录里真的编译，找到编出来的包才算过。
`check_table.py` 值得照抄思路，它这样保证空活过不去：

- `docs/port/` 下一份对照表都没有 → 不过；表里一行都没有 → 不过；
- 表头不是规定的四列、分隔行不对、某行不是四列、“出处”或“怎么做”为空 → 不过；
- “这次”不是 做 / 不做 → 不过；
- 每条“做”的行，“落在”必须是 `相对路径#符号`：路径必须在工程内、文件真的存在、文件里真的出现这个符号（按完整的标识符匹配）→ 否则不过；
- 被“落在”指到的文件里含 `TODO`、`FIXME`，或有空的点击处理 → 不过。

也就是：Agent 在表里承诺的每一条，机器都去代码里找到了对应的东西。写了承诺没写代码、写了代码但是空壳，都过不去。
它查不了的（行为和原来不一样、整条功能没列进表）留给审查站，提示词里要点名。

写自己的检查时：

- 退出码 0 才算过；失败原因打到标准错误，最后几行要让人和 Agent 都看得懂（Kernel 把输出的末尾交回动手方）。
- 不写文件到项目目录里；要编译就拷到临时目录。
- 不联网。依赖要预先放在一个只读目录里，用内核配置 `sandbox_read` 让沙箱看得到，再用环境变量把路径传给脚本。
- 缺环境（环境变量没给、工具不全）要明确失败并说缺什么，不要当成通过。
- 只用机器上肯定有的东西（`bash`、`python3` 标准库）。

## 10. 登记项目和检查命令

### 一条命令接上（推荐）

```bash
sia project onboard <所有者>/<仓库> --check "<检查命令>" [--line <pkg 或 Line 名>] [--queue own] [--seats <N>] --dry-run
```

先带 `--dry-run` 看它会做什么、每一步怎么撤销，再去掉 `--dry-run` 运行。它依次：

1. 查项目的仓库连得上、是私有的、目标分支在（或仓库是空的）。哪一样不对就拒绝，什么都不改（退出码 2）；
2. 本地队列时可以写一个本机的 git 目录代替 `<所有者>/<仓库>`：登记成 `local/<目录名>`，Kernel 的本机仓库里还没有目标分支时，把这个目录的 HEAD 推进去；
3. `--line` 写目录就装上这个包（同 `sia line install`），写名字就用装好的那条；都写进这个项目自己的登记；
4. 登记（同下面的 `sia project add`）、`--queue own` 时单提在项目自己的仓库（同 `sia project queue`）、`--seats N` 时从公用池最后几个席位里分 N 个只给它用（至少给 SIA 留一个；`--seats 0` 还回去）。这些一次写进内核配置，写之前整份重新查一遍；
5. 单提在 SIA 的 GitHub 队列时，在 SIA 的仓库建标签 `project:<项目名>`，好在网页上开单时选它；
6. 说第一张单怎么开、正文写什么（第 12 节）。

- 再运行一次同一条命令什么都不改，会说“什么都没改”。中途失败（退出码 1）时做成了的留着，再运行一次接着做。
- 项目名默认从仓库名来（小写，别的字符换成连字符），要别的名字用 `--name`。已经登记过的按仓库找回来；没写的选项保持原样，所以 `--check` 只在第一次必填。
- SIA 撤不了的会先写明：SIA 仓库里的标签、推进本机仓库的起点。登记本身也还没有删除的命令（没有 `sia project offboard`），要人手从配置的 `projects` 里删。
- 它不查 Line 包写得对不对（Run 开工时才查），用第 7 节的办法先查。

### 手动登记

```bash
sia project add <项目名> <所有者>/<仓库> --branch main --check "<检查命令>"
```

- `<项目名>`：小写字母、数字、连字符，最长 40；不能叫 `sia`。
- `<所有者>/<仓库>`：GitHub 上的仓库。本地队列时也要写成这个形状（例如 `local/my-app`），它只是个名字。
- `--branch`：交付的目标分支，默认 `main`。不能以 `sia/` 开头。
- `--check`：必填。按 shell 的规则拆成参数列表存进配置，但**运行时不经过 shell**：不能用 `&&`、管道、重定向、`$变量`。要给环境变量就用 `env`：

```bash
sia project add my-app local/my-app --branch main \
  --check "env MY_TOOLS=<工具目录的绝对路径> bash ../line/tools/check.sh"
```

最多 20 个参数，每个最长 500 字符。同一个仓库的同一个分支只能登记一个名字。再运行一次 `project add` 就是改登记。

登记写进内核配置的 `projects`：

```json
{"projects": {"my-app": {"repo": "local/my-app", "branch": "main",
  "check": ["env", "MY_TOOLS=<工具目录的绝对路径>", "bash", "../line/tools/check.sh"]}}}
```

**本地队列时项目的仓库在哪**：Kernel 在自己的存储里给每个项目建一个裸仓库。`sia project list` 会印出“仓库在本机 <路径>”。
把项目的初始内容推进去（`git push <那个路径> HEAD:refs/heads/main`），做完的成果也从那里取（`git fetch <那个路径> main`）。
仓库是空的也可以：第一单做完时 Kernel 会建出目标分支。

Kernel 不接受的改动（碰到就交回或拒绝）：改了 `.github/`、目标含 `..` 或以 `/` 开头的符号链接、子模块。

## 11. 装包和更新包

```bash
sia line install <pkg>      # <pkg> 里面要有 line/
sia line list               # 装了哪些、现在用第几份、指纹
sia line back <名字>        # 回到上一份
```

然后说哪些项目走它：`sia project line <项目名> <definition.json 里的 name>` 写进这个项目的登记，只有它走；或在内核配置里写 `"line": "<name>"`，作为没写自己 Line 的项目的默认。`sia project line <项目名>`（不写 Line）回到默认。
写了名字但没装：写在项目登记里的，只有这个项目的 Order 不派；写成默认的，没写自己 Line 的项目的 Order 都不派。`sia status` 会说。`sia project line` 不接受没装的名字。

- Kernel 把 `line/` 抄一份进自己的存储，编号、记指纹。之后改 `<pkg>` 里的文件**不生效**，要再 `sia line install` 一次。
- 内容没变再装，Kernel 会说“就是这一份，没有重装”。
- 正在做的 Run 用它开工时那一份；新装的只影响之后开工的 Run。改项目走哪条 Line 也一样，正在做的不换。
- 几个项目走同一条 Line 时，新装的一份对它们都生效：`sia line list` 写着哪些项目的活用它。
- 把包从一台机器传到另一台时，注意第 16 节的 `._*` 文件。

更新的顺序：改包 → 用第 7 节的办法本地读一遍 → 传过去 → `sia line install` → `sia line list` 核对指纹 → 开一张小 Order 试。

## 12. 写 Order

Order 就是一张单：标题加正文。动手方和把关方**只看得到批准时锁定的正文**，看不到评论，也看不到你和别人说过的话。

- GitHub 队列：在仓库里开 issue，加标签 `project:<项目名>`，然后 `sia approve <编号>`。
- 本地队列：

```bash
sia order add --project <项目名> --title "<标题>" --body-file <正文.md>
sia order list
sia approve <编号>
```

`order add` 开出来的单没有批准；批准时锁定标题和正文，之后改正文不影响已锁定的内容。

### 正文写什么

SIA 自己的 Order 草稿有固定格式（`sia-live` 分支的 `docs/order-format.md`）。给项目的 Line 下单时正文是自由的 Markdown，但要写全这几样：

- **做哪一件**：哪一页、哪一个功能。说到“这一页”就写出它在源码里的位置。
- **材料在哪**：只读参考材料的绝对路径（这个路径要在 `sandbox_read` 里，否则沙箱里看不到），以及固定的版本（提交号）。
- **验收条件**：能观察到的结果，一条一条写。把关方拿它对照。
- **不做什么**。
- 引用别的单时把内容抄进来，不要只写编号：Agent 读不到那张单。

### 多大算合适

**一张 Order 做一个页面或一个功能。**

- 太大的 Order 会在第一站就超时：单次 Agent 调用有超时（`call_timeout_seconds`，默认 1800 秒），超了这次 Run 直接失败，不是暂停。把它拆小，不要先去调大超时。
- **会改到同一批文件的 Order 一张一张放。** 并行的 Run 各自从开工时的分支头出发；后合并的那个碰到冲突，会被交回动手方解决、重新审查、重新检查，
  每多一轮都要花时间和词元，最多交回 2 次，再合不上就失败。做法：这类 Order 批准一张，等它合并了再批准下一张。
- 互不相干的 Order（不同页面、不同目录）可以同时批准，让它们并行。
- 公共的东西（路由表、公共组件、入口文件）最容易撞：先用一张 Order 单独把它做好，再放依赖它的那些。

## 13. 运行和观察

```bash
sia serve                 # 常驻：有批准的 Order 就派，做完等下一张（parallel_attempts 要大于 1）
sia serve --until-idle    # 做完手头的就停下报告
sia status                # 每个 Run 到哪了、排队、暂停的闸、今天的词元
sia inbox                 # 等你回答或批准的事
sia stop                  # 叫停全部 Run，现场保留
sia resume                # 续做停在半路的
```

要让 `serve` 在退出终端后继续跑，用系统自己的办法放到后台（例如 `setsid nohup … &`），日志重定向到文件。停它用 `sia stop`，不要直接杀进程。

**事件**：`<home>/kernel/records/events.jsonl`，一行一条 JSON，只追加。常看的：

| 事件 | 意思 |
|---|---|
| `order_opened`、`item_approved` | 开单、批准 |
| `attempt_started`、`attempt_paused`、`attempt_ended` | Run 开工、停在半路、结束（看 `status` 和 `reason`） |
| `call_started`、`call_finished` | 一次 Agent 调用（带角色和站） |
| `candidate_checks_started`、`candidate_checks_passed` | Kernel 开始跑检查命令、通过 |
| `project_check_handed_back` | 检查没过，交回动手方 |
| `project_merge_conflict` | 合并冲突，交回动手方 |
| `program_exhausted` | 某家程序额度或词元到顶 |
| `line_installed`、`line_back` | 装了 Line 包、回到上一份 |
| `config_reloaded`、`config_reload_failed` | 派活进程重读配置成功、失败 |

同目录的 `summary.md` 是大白话摘要。每个 Run 的现场在 `<home>/work/<Run 编号>/`，日志在 `<home>/kernel/runs/<Run 编号>/`。

**只读控制台**：在控制台仓库里（不在 Kernel 里），一条命令开一个带口令的网页：

```bash
python3 <控制台仓库>/tools/serve.py <home> --port <port> --passcode-file <口令文件> --line <pkg>/line/console.json
```

- 默认只绑 `127.0.0.1`（`--bind` 可改）。从别的机器看，用 SSH 隧道把这个端口转到本机。没有 HTTPS，绑到外网地址时口令在路上是明文。
- 口令文件：权限必须是 600，口令至少 12 个字符，否则不启动。口令由用户本人放，不要和别处共用，不要写进任何文档。
- 没有任何写的接口。同一地址连错 5 次要等 60 秒。
- 每 5 秒重读一次主目录，时间线上每一段按 `console.json` 的名字和颜色画。

## 14. 配置参考

内核配置是 `<home>/kernel/config.json`，一个 JSON 对象，只有决定方写。`serve` 运行期间改了它，派活进程会自己重读；
改坏了就继续用改之前的那份，并记一条 `config_reload_failed`。

### 必填

| 键 | 类型 | 意思 | 例子 |
|---|---|---|---|
| `limits` | 对象 | `per_attempt_usd`、`per_attempt_minutes` 两项必填，都是大于 0 的数。没有默认值。时长只算真正在跑的时间 | `{"per_attempt_usd": 5, "per_attempt_minutes": 120}` |
| `agent` | 对象 | 用哪些程序，见 `agent.slots` | 见下 |
| `github` | 对象 | Order 队列在哪：`{"kind": "gh", "repo": "所有者/仓库"}` 或 `{"kind": "local"}` | `{"kind": "local"}` |
| `decision_maker` | 对象 | 决定方通道。真人用 `{"kind": "cli"}`（经 `sia inbox` 等命令答复） | `{"kind": "cli"}` |

### 席位和程序

| 键 | 类型 | 意思 | 例子 |
|---|---|---|---|
| `agent.slots` | 非空列表 | 每项写明两个身份各用哪个程序：`claude-code`、`codex`、`opencode`。可选 `agency`（项目名或 `sia`）把这个席位只留给某个项目。不认别的字段 | `[{"implementer": "opencode", "reviewer": "opencode"}]` |
| `parallel_attempts` | 整数，至少 1，默认 1 | 同时最多几个 Run。写 1 时 `serve` 做完就退出，不常驻。席位按顺序循环使用：`slots` 只写一项、这里写 4，就是 4 个 Run 都用那一项的程序。有席位写了 `agency` 时，`slots` 的项数必须正好等于它，且它要大于 1，并至少留一个不写 `agency` 的给 SIA | `2` |
| `models` | 对象 | 给 **Claude Code** 实例指定模型：可写 `implementer`、`reviewer`、`triage`、`keeper`；`stations` 是 `{站的节点 id: 模型名}`，按站写的优先于按身份写的；`codex` 是同样四个身份的 `{"implementer": …, "reviewer": …}`，给 Codex 实例。OpenCode 的模型在 `opencode.model` | `{"reviewer": "<model>", "stations": {"plan": "<model>"}, "codex": {"implementer": "<model>"}}` |
| `program_env` | 对象 | 按程序另给代理变量。程序只认 `claude-code`、`codex`；变量只许是 `https_proxy`、`http_proxy`、`all_proxy`、`no_proxy`（大小写都行）；值只许指向本机端口 | `{"codex": {"https_proxy": "http://127.0.0.1:7890", "all_proxy": "socks5://127.0.0.1:7891"}}` |
| `plan_limits` | 对象 | 每个 Run 里每家程序最多调用几次，默认 80 | `{"opencode": {"per_attempt_calls": 120}}` |
| `pause_after_failures` | 整数，至少 1，默认 5 | 一家程序连着几个 Run 没做成就暂停给它派新活，等 `sia unpause` | `5` |
| `self_resume` | 对象，默认开着 | 停下的 Run 在原因过去之后自己接着做（内核进程意外退出、被系统结束、GitHub 连不上；ADR-0033）。`enabled` 默认 true；`max_per_run` 每个 Run 最多自己续几次，默认 3；`backoff_seconds` 第二次起要隔多久，默认 60，之后每次乘 4。人叫停的、到上限的从不自己续。写错按关着处理 | `{"enabled": false}` |

### OpenCode（Linux）

席位里用到 `opencode` 时必须有这一节：

```json
{"opencode": {
  "binary": "<opencode 程序的绝对路径>",
  "provider": "gateway",
  "model": "<model>",
  "base_url": "https://<gateway-url>",
  "api": "responses",
  "key_file": "<home>/kernel/model.key",
  "limits": {"per_call": 1000000, "per_run": 5000000, "per_day": 20000000}
}}
```

| 键 | 规则 |
|---|---|
| `binary` | 绝对路径，文件要存在；它所在的目录要在系统目录里或写进 `sandbox_read`，否则沙箱里看不见，拒绝启动 |
| `provider` | 自己起的名字：小写字母、数字、连字符 |
| `model` | 网关上的模型名 |
| `base_url` | 必须 `https://` 开头，不带用户名、查询串 |
| `api` | `responses`（默认）或 `chat`：网关提供哪种接口 |
| `key_file` | 绝对路径。文件必须是你自己的普通文件、权限 600、一行、没有空格；不能经过符号链接；不能在 Agent 读得到的目录里（SIA 主目录里只能放在 `kernel/` 下） |
| `limits` | `per_call`、`per_run`、`per_day` 三项必填，大于 0 的整数，单位是词元。由 Kernel 在转发处数，按本机日期每天归零 |

沙箱里的 OpenCode 没有网络，也拿不到密钥：它连沙箱里的一个本地端口，Kernel 在沙箱外换上真密钥转给网关。

### 沙箱、超时

| 键 | 类型 | 意思 | 例子 |
|---|---|---|---|
| `sandbox_read` | 绝对路径列表 | 只在 Linux 用：沙箱里另外只读看得到的目录或文件（程序本体、构建工具、依赖缓存、只读的参考源码）。每项必须存在、规整、不经过符号链接；不能是或包含用户主目录、SIA 主目录、Kernel 代码目录，也不能在 SIA 主目录里面；不能在 `/etc`、`/run`、`/proc`、`/sys`、`/dev`、`/root` 和主目录下的 `.ssh`、`.config`、`.claude`、`.codex`、`.gnupg`、`.docker`、`.aws` 这些位置 | `["<工具目录>", "<参考源码目录>"]` |
| `call_timeout_seconds` | 大于 0 的数，默认 1800 | 单次 Agent 调用的超时。超了这次 Run 失败 | `2400` |
| `checks_timeout_seconds` | 大于 0 的数，默认 600 | 检查命令的超时 | `900` |

### 项目和 Line

| 键 | 类型 | 意思 | 例子 |
|---|---|---|---|
| `projects` | 对象 | `{项目名: {"repo", "branch", "check", "queue", "goal", "line"}}`。用 `sia project onboard` 或 `sia project add` 写。`check` 是参数列表；`queue` 是 `sia`（默认，单提在 SIA 的队列里、用标签指过去）或 `own`；`goal` 是一段文字；`line` 是这个项目走的那条装好的 Line（`sia project line`），不写就跟下面的 `line`。写错一处，所有项目的 Order 都不派 | 见第 10 节 |
| `line` | 字符串 | 没写自己 Line 的项目的 Run 走哪条装好的 Line。不写就走默认 Line | `"page-port"` |
| `remote_checks` | 对象 | 合并前把要合并的那棵树经 `ssh` 送到另一台机器的 `bwrap` 里再验一次。见下 | 见下 |

`remote_checks` 的一条：

```json
{"remote_checks": {"build-linux": {
  "host": "<ssh 配置里的别名>",
  "root": "<那台机器上的绝对路径，至少两级>",
  "command": ["bash", "tests/remote-check.sh"],
  "read": ["<那台机器上要只读看到的目录>"],
  "minutes": 15, "tree_mb": 50, "disk_mb": 2000,
  "required_for": ["my-app"],
  "unreachable": "block"
}}}
```

名字和 `host` 都是小写字母开头的小写字母、数字、连字符。`host` 只能写 `ssh` 配置里的别名。`minutes` 不超过 600，`tree_mb` 不超过 1024。
`required_for` 里写项目名（或 `kernel-line`）：这些对象合并前必跑。`unreachable` 是 `block`（默认；连不上就停在半路，好了 `sia resume`）或 `allow`（放行，交付说明里写“没验证”）。
结果三种：过、没过（交回动手方）、没验证（连不上、那头环境不行）。不认别的字段；写错只关掉这一条，但必跑的那条写错按“没验证”处理。
另外，默认 Line 里，Order 正文单独一行写 `远程检查：<名字>`，动手方就会被告知可以在 Run 里主动要求跑它（在 `.sia/result.json` 写 `{"remote_check": "<名字>"}`），一个 Run 最多 3 次。按 Line 包走时提示词里不带这段说明，这个请求能不能用未核对。

### SIA 自己用的（搭项目 Line 时一般不开）

| 键 | 意思 | 最小例子 |
|---|---|---|
| `kernel_line` | 让 SIA 改自己的 Kernel。默认关。字段：`enabled`、`approver`（`coordinator` / `shadow` / `checks`）、`publish`、`base_branch`、`branch_prefix`、`max_waiting`、`per_day`、`require_guard`、`checks_timeout_seconds`、`tests_start_within_seconds`、`core_tier`、`scope`、`core_trap`、`suite_names`。写错就当没开。Linux 上不能用 | `{"enabled": true}` |
| `keeper` | 看护 Agent（ADR-0026）：定时起一个实例办例行事，内核核对后才办。默认关。字段：`mode`（`off` / `shadow` / `on`）、`interval_minutes`、`allow`、`max_actions_per_round`；批准 Order（ADR-0032）：`orders`（`off` / `advise` / `act`，advise 只记下判定、由人决定，act 照判定办，还要 `mode` 是 `on`）、`orders_per_round`、`orders_per_day`。写错整个当没开。`allow` 里不再写 `approve_order`。要 `parallel_attempts` 大于 1 | `{"mode": "on", "orders": "advise"}` |
| `picking` | 队列空时 SIA 自己选活。默认关。字段：`enabled`、`auto_approve`、`auto_approve_per_round`、`max_drafts`、`max_open_items`、`max_empty_rounds`、`max_failed_items`、`goal_repo`（可不写：`"所有者/仓库"`，主人定目标、回答选活提问的私有仓库，见 ADR-0024 附）。只跑一条项目 Line 的部署不要开 | `{"enabled": true}` |

一份只跑项目 Line 的 Linux 配置，就是 [operator-guide.zh.md](operator-guide.zh.md)“快速开始二”那一份加上 `projects` 和 `line`。

## 15. 更新一个在跑的部署

三样东西各有各的命令，互不替代：

| 换什么 | 命令 | 要点 |
|---|---|---|
| Line 包 | `sia line install <pkg>` | 之后开工的 Run 用新的；`sia line back <名字>` 回去 |
| Kernel | `sia switch-kernel <标签或提交> --repo <内核仓库>` | 第一次要给 `--repo`，之后记住。正在做的 Run 照旧用开工时的 Kernel 做完；在跑的派活进程下一轮自己换成新的，不用停工。两份 Kernel 的状态格式不同时改走排空（退出状态 3）：不派新活，等在跑的停下再换。`--back` 回上一份 |
| SIA 可改部分 | `sia switch-sia <提交或标签> --repo <仓库>` | 有 Run 在进行、停在半路，或 `serve` 在跑时拒绝：先 `sia stop`，把半路的 `resume` 完或 `abandon`。换之前走完整检查，其中一步要真的调一次模型，所以网关和密钥要先通。没过不换。`--back` 回上一版 |

**顺序规矩：先换 Kernel，等派活进程换过去，再写只有新 Kernel 才认识的配置项。**
派活进程读配置时用的是它当时那份 Kernel 的规则。先写了新键，旧 Kernel 不认，就记 `config_reload_failed`，继续按改之前的配置跑，新键等于没写；
如果这时派活进程重启，还可能直接起不来。所以：

1. `sia switch-kernel <新版本>`；
2. 用 `sia status` 或事件里的 `kernel_switched` 确认换了，等派活进程进入下一轮；
3. 再改 `config.json`，看到 `config_reloaded` 才算生效。

反过来，回退 Kernel 之前，先把只有新 Kernel 认识的配置项去掉。项目登记里的 `line` 就是一个：不认识它的旧 Kernel 不报错，而是让这个项目走配置里默认的 `line`；在旧 Kernel 上对这个项目运行 `sia project add`，还会把它的 `line` 从登记里删掉。回到新 Kernel 后用 `sia project line` 再写上。

换上认识项目自己 Line 的 Kernel 后，配置里写了默认 `line` 的主目录有两处说法变了，行为不变：`sia project list` 在跟默认走的项目后面写“走 Line X（主目录默认的）”；`sia line install` 装好后的提示改成让一个项目走它用 `sia project line <项目名> <名字>`，不再说在配置里写 `"line"`。

没有看护程序的机器上（Linux 目前就是），新 Kernel 出问题不会自动换回，换完要自己盯一会儿。
不要直接在正在运行的那份代码目录里切提交：有 Run 在跑时，进程会读到换了一半的代码。用 `switch-kernel`，它会另存一份。

## 16. 出了问题怎么查

先看 `sia status`，再看 `events.jsonl` 里那个 Run 的最后几条。下面是真实遇到过的。

**装包后 Run 一开工就失败，报“Line 包里的站不合格：'utf-8' codec can't decode byte …”**
在 macOS 上用 `tar` 打包时，系统给每个文件加了一个 `._<文件名>` 的伴生文件。`stations/._page-plan.json` 也以 `.json` 结尾，被当成 Station 读，内容是二进制，整个包就不能用。
`tools/` 下的 `._*` 文件不会让包失败，但会被当成脚本列进提示词。打包时关掉它，再重装：

```bash
COPYFILE_DISABLE=1 tar -czf line.tgz -C <pkg> line
```

传过去之后先 `find <pkg>/line -name '._*'` 看一眼，应该什么都没有。

**Run 失败，原因是“一次调用超过了单次超时”**
Order 太大，Agent 在一站里一次做不完。常见于第一站（分析整个应用）。这是失败不是暂停：Kernel 会撤下批准并给单加 `sia-failed`。
把 Order 拆成一页或一个功能一张，重新批准（`sia approve` 会去掉 `sia-failed`）。调大 `call_timeout_seconds` 只在确认 Order 已经够小时才用。
另一种样子相同的情况：网关地址或密钥不对时，OpenCode 不马上报错而是一直重试到超时，这段时间词元一直是 0。开工几分钟词元还是 0，就 `sia stop` 去查地址和密钥。

**Run 超时失败，而那一站的输出文件是空的**
模型那一端的用量额度用完了（网关回 429，写着几点重置）。OpenCode 不报错，一直重试到单次超时，样子和“Order 太大”一样。
分辨办法：看 `<home>/kernel/runs/<Run 编号>/` 下那一站的 `.out` 文件，大小是 0 就不是 Order 的问题。等额度重置后重新批准那张单。
Kernel 目前认不出这种情况（不会自己暂停、到点续做），要人看；把相关的 Order 一张一张放也能把用量摊开。

**Run 被反复交回，事件里是 `project_merge_conflict`**
两个并行的 Run 改了同一批文件。后合并的被交回解决冲突、重新审查、重新检查；交回 2 次还合不上就失败。
已经在跑的让它跑完；之后这类 Order 一张一张批准（第 12 节）。

**检查没过被交回，事件里是 `project_check_handed_back`**
看交回原因里检查输出的末尾。如果是环境问题（工具目录没进 `sandbox_read`、环境变量没在检查命令里给、依赖要联网），Agent 改不好，交回两次后失败：
去修内核配置或检查命令。检查脚本要在缺环境时明确说缺什么。

**`sia status` 说某家程序暂停派活，“到了每天的上限”或“额度用完”**
OpenCode 的词元到了 `opencode.limits.per_day`：正在做的 Run 按叫停停下，这家程序暂停到本机下一个零点，到点由在跑的 `serve` 自己接着做。这不算 Run 失败，批准也保留。
想早点恢复：只调高 `per_day` 不够。暂停的时间记在 `<home>/kernel/state/programs.json`（每家程序一条，带 `until`），Kernel 没有清它的命令。
从代码看，决定方 `sia stop` 之后调高 `per_day`、删掉这个文件里那家程序的一条，再 `sia serve`，就会恢复；这一步是手改 Kernel 的存储，**未核对**（没有实际跑过），改之前先备份。
今天已用的词元记在 `<home>/kernel/state/tokens.json`，不要为了绕过上限去改它。
如果到的是 `per_call` 或 `per_run`，那个 Run 停成“到了资源上限”：调高对应的上限，再 `sia resume`。经常撞 `per_run`，多半是 Order 太大。

**`sia status` 说“连续 N 次没做成，暂停派活”**
一家程序最近 `pause_after_failures` 个 Run 全失败。先看失败原因（多半是同一个：包坏了、检查环境不对、网关不通），修好后 `sia unpause`。

**控制台上的席位比 `parallel_attempts` 少**
控制台按 `agent.slots` 的项数画席位。`slots` 只写了一项而 `parallel_attempts` 是 4 时，Kernel 确实同时跑 4 个 Run（席位循环使用），但控制台只画 1 行。
把 `slots` 写满（重复同一项写 4 次）就一致了。

**事件里出现 `config_reload_failed`**
`serve` 运行期间配置被改成了 Kernel 不接受的样子。派活进程继续按改之前的配置跑，所以看起来“改了没反应”。事件的 `reason` 写着哪里不对。
常见原因：JSON 写坏；写了当前 Kernel 还不认识的键（先 `switch-kernel`，见第 15 节）；`sandbox_read` 里的路径不存在；`slots` 里多了不认识的字段。
改好保存，看到 `config_reloaded` 就恢复了。

**项目的 Order 批准了却不派**
`sia status` 会说原因：`projects` 写错了；单指向的项目没登记；项目登记的 Line 没装（“项目 X 登记的 Line Y 还没装”，只有它的单不派）；配置里写了默认的 `"line"` 但没装（没写自己 Line 的项目的单都不派）。`parallel_attempts` 是 1 且 `serve` 已经退出时也不会派，重新 `sia serve`。

**Run 失败，原因里有“这一版 SIA 可能还不认 Line”**
主目录里的 SIA 运行版本太旧，不懂 Line 包。用 `sia switch-sia` 换成认 Line 的版本。新建主目录时，第一次 Run 之前就要确认代码目录里的 `sia/` 是对的那一版。

**Run 失败，原因是“要推出去的这一份和把关方审查过的对不上”**
定义里审查站前面没有 `review_copy` 闸门，或动手方在审查之后又改了实现区。补上闸门（第 3 节）。

**审查明明写了通过，Run 还是按不通过收尾**
Kernel 只认审查轮（提示词以 code-review 开头的那一轮）里写进 `.sia/result.json` 的判定。模型第一轮没写、后来才补的，可能不被承认。
换模型后最容易在这里白跑：先拿一张很小的 Order 验证审查站能一次交出 `verdict`。

**`sia switch-sia` 被拒，或停在自检上**
有 Run 在进行或停在半路时它拒绝。自检要真的调一次模型：网关不通时会卡在那一步直到超时。

## 17. 清单

写包：

- [ ] `definition.json` 的 `name` 是小写字母、数字、连字符，和项目登记里的 `line`（或配置里默认的 `"line"`）一致
- [ ] 每个节点的 `id` 合写法、不撞保留名；`seat` 都写明了
- [ ] 审查站引用的 Station 有 `"reviews": true`；审查站写了 `reject_to` 和 `max_reworks`
- [ ] 审查站前面有 `review_copy` 闸门
- [ ] 相邻站的 `inputs` / `outputs` 对得上；第一站只要 `request`
- [ ] 每个节点的角色在 `definition.roles.json` 里有提示词
- [ ] 提示词里：交什么文件、放哪、格式；产物只交路径；先解决“【内核说明”；动手方自己跑检查命令
- [ ] `console.json` 的 `id` 和节点 `id` 一致
- [ ] 用第 7 节的命令读了一遍包，打印“能用”

写检查：

- [ ] 检查脚本在 `line/tools/` 里，不在项目仓库里
- [ ] 空的工程、空的实现、只写了承诺没写代码，检查都过不去（各试一次）
- [ ] 不联网、不往项目目录写东西、缺环境时明确失败
- [ ] 在目标机器的沙箱条件下真的跑通过一次

部署：

- [ ] 内核配置：`limits`、`agent.slots`、`parallel_attempts`（常驻要大于 1）、`github`、`decision_maker`
- [ ] 用 OpenCode：`opencode` 一节写全，密钥文件权限 600、放在 `<home>/kernel/` 下，由用户本人放
- [ ] `sandbox_read` 包含：程序本体、构建工具、依赖缓存、Order 里要读的参考材料
- [ ] `sia project onboard … --dry-run` 看过要做什么，再运行一次真的做；再运行一次说“什么都没改”
- [ ] 登记了项目和检查命令；项目内容已经推进仓库
- [ ] 打包时用了 `COPYFILE_DISABLE=1`，目标机器上没有 `._*` 文件
- [ ] `sia line install`（或 onboard 的 `--line`），`sia line list` 看到它、写着这个项目的活用它
- [ ] `sia status` 没有报配置、项目、Line 的问题

第一张 Order：

- [ ] 只做一个页面或一个功能；正文写了材料的绝对路径、验收条件、不做什么
- [ ] 先 `sia serve --until-idle` 跑这一张，看它走完每一站、检查通过、合并
- [ ] 故意做坏一处（例如留一个 TODO），确认检查会退回
- [ ] `sia status` 里的词元数和网关那边对得上
- [ ] 之后再常驻；会改同一批文件的 Order 一张一张批准
