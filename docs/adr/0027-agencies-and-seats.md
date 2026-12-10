# ADR-0027：一个 Kernel，几个 Agency；席位是带标签的东西

状态：**草案，等独立审查**（2026-12-10）。没有写任何代码。接在 ADR-0025（外部项目）上；改动点的行号对着 master `9a95dd8`。
0026 这个号留给还没合并的看护 Agent（分支 `kernel/keeper`）。

## 要解决什么

用户原话：“sia-console也没有 issues？”；“好像提单提错了”；“我的意思是不是可以再开一个 sia 他的目标是给 sia-console 运行？”“或者给一两个席位给这个项目”；
“然后席位要分类、分模型、分 harness（claude code 、codex 之类的）”；“席位之后我还可能有 opencode、pi、workbuddy 这种的，你要考虑多种席位上面可以按照标签选择”；
“还有跑在哪个机器上的这种逻辑，比如这台机器，之后还有其他机器跑了 codex 之类的”。

决定方代理据此定的（本记录照办，不再讨论）：一个 Kernel、一个席位池、一份套餐；SIA 和每个登记的项目各是一个 **Agency**；项目的单提在项目自己的仓库；
席位按配置固定分给 Agency，先不做借用；席位用开放的标签描述；远程机器只设计接口、不实现；没写新配置时行为和今天一模一样。

现状里和这件事有关的三个事实（都是这次查出来的）：

1. **“工位”现在不是真的位子。** 派活只数“空几个”（`parallel.py:211`），位子号由每个 Run 自己的进程在第一次调用智能体时才抢（`supervisor.py:280`），抢的时候没有锁；停下的 Run 续做时沿用旧号，不看有没有人。
   按正式记录回放：255 次分工位里，有 27 次分到或回到的号上当时还有别的 Run。所以“给 console 一个席位”不能只在配置里加个标签，得先由派活进程定位子。
2. **编号到处只是一个数字。** 批准、占用、来源、待补做、分诊记录都用 `541` 这样的数字认单。一有第二个仓库，console 的 #3 和 SIA 的 #3 就是同一个键。
3. **Kernel 派活不看优先级。** `next_item` 取编号最小的；`p0/p1/p2` 只有 SIA 的选活规矩在用。

## 决定一：Agency 和它的队列

### 配置

在已有的项目登记上加一个键；不写就是 `"sia"`（今天的样子：单提在 SIA 仓库，用 `project:<名字>` 标签指过去）：

```json
"projects": {
  "console": {"repo": "William2333ZZ/sia-console", "branch": "main", "check": ["npm", "test"],
              "queue": "own"}
}
```

- 用 `sia project queue console own` 写；`sia project add` 重新登记时保留这个键（现在会整条覆盖，`projects.py:151`）。
- 打开时 Kernel 查一次：仓库要开着 issue，而且是**私有**的；公开的不让开。理由：Kernel 会往单上写分诊理由、Run 编号、决定方的答复，公开仓库里这些是对外发布；别人还能在公开仓库里提单，单的标题会进分诊材料。公开仓库以后要用，由用户另定。
- SIA 自己不用登记，名字是保留字 `sia`；项目不许叫 `sia`。

### 代码形状：一张“桌子”

新类型 `Desk`（新文件 `kernel/desks.py`），把一个队列要用的东西绑在一起：**名字、GitHub 通道、批准记录、待补做清单**。
`desks.of_run(k, a)` 给一次 Run 的桌子，`desks.all(k)` 按顺序给全部（SIA 在前，项目按名字）。`workflow_host.channel(k)` 和 `Items(k.kernel_dir)` 这两个裸入口去掉，
共 43 行改成从桌子上拿。这样“拿 console 的编号去 SIA 的仓库关单”写不出来，不靠人记得。

一次 Run 开工时把桌子的仓库名记进自己的状态（`a["item"]["queue"]`，值是 Agency 名），中途改配置、删登记都不影响它收尾。

### 存在哪

| 东西 | SIA 的（不变） | 项目的（`queue: own`） |
|---|---|---|
| 批准和锁定 | `state/items.json` | `state/projects/<名字>/items.json` |
| 待补做的 GitHub 写操作 | `state/github-todo.json` | `state/projects/<名字>/github-todo.json` |
| 认一张单 | 数字 `541` | `console#3`（在代码里是 `(队列, 数字)`） |

**必须分开存，不能在旧文件里加 `"console#3"` 这样的键。** 旧 Kernel 读 `items.json` 时对每个键做 `int()`，退回旧版会当场崩；
旧 Kernel 看到待补做清单里的 `{"op": "close", "issue": 3}` 会去关 SIA 的 #3。由此定一条规矩：

> **旧 Kernel 会当成 SIA 编号去读的字段里，永远不放项目的编号。** 交付记录的 `file_issue` 事件、分诊记录、决定方待办里，项目的单写在新字段 `ref: "console#3"`，原来的 `issue` 字段留空。

唯一例外是 Run 状态里的 `item.number`（编排方案要用）。它的后果查过了：旧派活进程会把 SIA 同号的单当成“有人在做”而不派；旧内核起的 SIA Run 若恰好和没结束的项目 Run 同号，会被当成重复派的收掉。
现在 SIA 开着的单最小是 #20、sia-console 还没有单，要同时满足“退回旧内核 + 同号 + 都没结束”才会发生，而且能重派，所以接受；退回前先让项目 Run 结束或放弃就没有。
`STATE_FORMAT` 不加一（旧内核只是看不见新文件，不会误读）。

### 逐项说明

- **批准**：`sia approve 541` 照旧；项目的写 `sia approve console#3`（也认 `console:3`）。没写队列名的数字永远是 SIA 的，不猜。`queue: own` 之后，在 SIA 仓库里新批准带 `project:console` 的单会被拒，并说明该提到哪。
- **锁定**：规则不变。项目桌子上锁定的单一律记 `project: <名字>`，不需要标签。
- **优先级**：项目队列按 `p0 → p1 → p2 → 没标`，同级取编号小的。SIA 的队列照旧只按编号（“没有新配置就和今天一样”）；要改 SIA 的是另一件事。
- **不派的**：`sia-failed`、没批准、没锁定、来源 Run 没结束、前提没关掉，每张桌子各判各的。同时带 `kernel-line` 的项目单照旧拒绝（ADR-0025）。
- **选活**：只给 SIA 选，只看 SIA 的队列和 SIA 的空席位；项目的单不再出现在“未关闭的工作项”材料里。进行中的项目 Run 仍列出来，照旧注明不动 SIA 的文件。
- **后续单、规格、任务单**：项目 Run 建的都建在项目仓库，`blocked_by`、“Part of #N”、分诊建议、并入，编号都是本仓库的。编排方案不用改，它看到的仍是数字。
- **问题**：决定方的待办仍是一个（`sia inbox`），每项写明属于哪个 Agency；答复留痕写到那张单自己的仓库。
- **分诊 Agent**：给它的材料换成那张桌子的单。它的判断依据（SIA 的目标、决定规则）不适用于项目，所以项目的事**最高只到 shadow**（给建议、由决定方拍板），等项目有自己的目标文档再放开。
- **项目仓库连不上**：只停那一张桌子，隔 30 秒再试，派活进程和别的 Agency 不受影响。SIA 的仓库连不上仍是今天的处理。
- **看护 Agent（ADR-0026，没合并）**：它只认 SIA 的单，项目的一概不碰；合并时要把它用到的 `channel`、`Items` 换成 SIA 的桌子。谁后合谁改。

### 跨仓库的引用

- 文字里的裸 `#3` 指本仓库。Kernel 自己写的、指向别的仓库的，一律写全 `William2333ZZ/sia#541`，GitHub 会自动变成链接。PR 正文的“对应的工作项”改成写那张单真正在的仓库（`projects.py:893` 现在写死 SIA 仓库）。
- **跨仓库的前提**：GitHub 允许 blocked by 指向别的仓库，而现在只取数字（`github_channel.py:339`），会把 sia#5 误当成 console#5。改成带上仓库：本仓库的照旧；指向另一张桌子的去那张桌子查；指向别处的不派，并写明原因。
- **项目 Run 发现毛病在 SIA 的 Line 里**：`file_issue` 请求加可选的 `"target": "sia"`。建到 SIA 仓库，只带 `needs-triage` 和 `from:<项目>`，不批准；同一次 Run 最多 2 张；项目 Run 不能给它打分诊标签，也不能碰 SIA 的其他单。是不是 Line 的毛病由实例判断，Kernel 只守数量和不批准。SIA 的 Run 不能往项目仓库提单。第 1 步不做，那之前一律提在项目仓库，由决定方转。

## 决定二：席位

### 第 1 步：在现有 slots 上加一个键

```json
"agent": {"slots": [
  {"implementer": "claude-code", "reviewer": "claude-code"},
  …
  {"implementer": "claude-code", "reviewer": "claude-code", "agency": "console"},
  …
]}
```

- 没写 `agency` 的席位是**公用池**，给 SIA 用；写了的只给那个 Agency。
- 一个项目**一个席位都没分到**：和今天一样用公用池（SIA 没有可派的单时才轮到它）。**分到了**：只用自己的，自己的忙就等，空着也不借给别人。
- 有任何席位写了 `agency` 时，slots 的个数必须等于 `parallel_attempts`，且大于 1；写错了拒绝（运行中改坏就沿用改之前的，今天就是这样）。`agency` 指向没登记的项目：那个席位空着、`sia status` 写明，别的照常。
- **从这时起，位子由派活进程定**，写进 Run 状态后才起总控；总控看到已经定了就不再抢（`supervisor.py:282` 已有这个判断）。一个位子同一时刻只给一个 Run。所有续做的入口（决定方答完、登录恢复、套餐恢复、`sia resume`）都走同一个“给它找个位子”。
- **续做**：要同一个 Agency、而且程序和它开工时的一样（会话接不到别的程序上）。配置里已经没有这样的席位时，借用任何一个程序对得上的空位做完，记一条 `seat_borrowed`；只限已经开工的，新活不借。
- 没有任何席位写 `agency`：今天的代码原路走，包括上面说的位子会重。不顺手修，免得“默认不变”说不清；修它就是第 3 步把默认也换过来。
- 总共几个 Run 同时跑仍由 `parallel_attempts` 管；每个 Run 的时长、美元、调用次数上限，叫停、派活闸、登录自检都不变。

对正式运行就是：第 6 个 Claude 席位加上 `"agency": "console"`，其余 5 个 Claude + 2 个 Codex 归 SIA。

### 以后：席位登记

```json
"seats": [
  {"id": 1, "harness": "claude-code", "machine": "local"},
  {"id": 6, "harness": "claude-code", "machine": "local", "agency": "console", "category": "frontend",
   "model": {"implementer": "opus", "reviewer": "opus"}, "tags": {"speed": "fast"}},
  {"id": 7, "harness": "codex", "machine": "local"}
]
```

- `id` 是正整数，登记后不变；删掉一个不会让别的改号。画图按 `id` 排，所以顺序固定。一个席位一套程序，动手和把关都用它（用户定的“自己写自己审”）；要拆开写 `"roles": {"reviewer": {"harness": "codex"}}`，旧配置里的混搭靠它原样表达。
- **标签**就是键值对。Kernel 认识的五个：`harness`、`model`、`machine`、`agency`、`category`；`tags` 里随便加，Kernel 不解释，只用来匹配和记录。前三个是事实，由登记表定，`tags` 里不许重名。
- **要求**：`{"implementer": {"harness": ["codex"], "category": ["frontend"]}}`，每个键写允许的值；席位没有那个标签就算不符合。v1 只能由配置按 Agency 写（`"needs"`）；写在 Order 里、锁定时一起锁，是以后的事。不写就是没有要求。
- **替补**：代替写死的“另一家”（`agents.py:260`）。某个席位的程序被闸挡着，就按 `id` 顺序找下一个符合要求、空着、没被挡的席位；没有就等。
  只有不经派活进程开工的（`sia run`、并行数为 1）才在原席位上换程序：按席位顺序取第一个符合要求、没被挡的程序。只配两家时，这和今天的结果一样（有测试对照）。
- 旧的 `agent.adapter` / `agent.slots` 一直认：读进来翻译成席位（第 n 个 → `id: n+1`）。两样都写就拒绝启动，不猜以哪个为准。

### 程序（harness）登记：加第三家等于加一份说明

每家一个文件 `kernel/harnesses/<名字>.py`，交出同一个 `Harness`，别处不许再按程序名写分支：

| 它要回答的 | 今天散在哪 |
|---|---|
| 名字、给人看的叫法、用哪份套餐额度、报不报美元 | `agents` `records` `plan_usage` `publish` 各一份 |
| 怎么启动、怎么读结果、提示要怎么改写 | `agents` 的适配类 + `launcher` 的 argv |
| 各角色默认用什么模型 | `launcher.MODELS` / `CODEX_MODELS` |
| 沙箱里另外要放行什么（文件、系统服务、端口） | `launcher.READ_ALLOWLIST`、`_codex_rules` |
| 假主目录怎么准备、续会话留哪些文件、调用后要收回什么 | `launcher.prepare_state`、`adopt_codex_login` |
| 怎么算登录好了、怎么自检、坏了让人做什么、登录怎么交给实例 | `login_check`、`supervisor` |
| 怎么认出额度用完、登录失败；怎么读额度和词元 | `agents` 的两个正则、`plan_usage` |
| 沙箱里有没有 Agent 工具、技能怎么用 | `agents.CODEX_PREAMBLE` |

派活闸、登录自检按程序分开：一家登录坏了只停它的席位。现在是全停（`parallel.py:240`、`:289`），多一家不常用的程序就会拖垮全部。

**加一家程序的步骤，缺一步它的席位就不开，也不会被替补选中：**

1. Kernel 改动：写说明文件和假件，走现有的内核变更和独立审查。说明里逐条列出要的放行，每条写明为什么、有什么风险（格式照 `launcher.READ_ALLOWLIST`）。
2. **用户决定放行**：`sia harness show <名字>` 用大白话列出全部放行、要什么登录、占哪份套餐；`sia harness allow <名字>` 记下同意，连同这份放行清单的指纹。清单以后变了，同意自动失效，席位停下再问。实例写不了配置，自己批不了。
3. **用户做登录**：本人在终端做，Kernel 不经手密码。登录放 SIA 专用的位置，不用用户自己的那份。
4. 隔离篡改测试对这家程序全跑一遍；真机走一单。
5. 才能在 `seats` 里写它。

`claude-code`、`codex` 视为已同意（它们今天就在用），指纹写死在代码里作为起点。

## 决定三：机器只留接口

`machine` 是标签，v1 只有 `"local"`；写别的值拒绝启动。现在一次调用的全部动作收进一个接口 `Machine`，本机实现就是把 `_run_process` 那段搬过去，不改行为：

| 接口 | 本机 | 远程要补什么 |
|---|---|---|
| `put(现场) / get(现场)` | 什么都不做 | 传过去、传回来。传回来的当不可信内容收：用 ADR-0025 那套落树（查路径、不跟随链接、查同名），不用 rsync / scp 直接覆盖 |
| `run(实例, 命令, 标准输入)` | `sandbox-exec` | **沙箱要在那台机器上重新立起来、重新证明**：macOS 的规则 Linux 用不了。没有对应的隔离测试在那台机器上全过，这台机器就不能登记 |
| `kill(实例)` | 杀进程组 | 断网时杀不到，所以那边要有自己的看守：和 Kernel 断开满 N 秒、或到了时长上限，自己杀掉 |
| `alive(实例)` | 看进程号 | 心跳带租约：租约没过期之前，Kernel 不许把这个 Run 当成死的重派，否则两边同时做 |
| `login(程序)` | 专用登录目录 | **凭据留在那台机器上**，Kernel 只问“好不好”，不传、不存、不读 |
| 每 Run 上限 | Kernel 计时 | 两边都计，先到先停；用量由那边报，按不可信数字处理，Kernel 自己另数调用次数 |

不变的底线：推送、合并、批准只在 Kernel 这台机器上；GitHub 凭据不出这台机器；交付记录只由 Kernel 写。还有一条现在就要承认：远程机器的管理者能改那边的一切，所以远程的“检查通过”不能算数，**检查永远在本机再跑一遍**。
额度闸要改成按“套餐账号”记，而不是按程序：两台机器登同一个账号共用额度，登不同账号则不共用。加一台机器照样走上面“用户决定放行 → 用户做登录 → 测试”那几步。

## 决定四：给时间线用的记录

Run 状态加 `agency`、`seat`（从 1 起，等于 `slot + 1`）、`seat_tags`（开工时的标签快照，之后改配置不改历史）。新事件：

| 事件 | 内容 | 什么时候 |
|---|---|---|
| `seats_configured` | 全部席位和标签 | 派活进程启动、配置变了 |
| `seat_taken` | `seat`、`agency`、`attempt`、`item`（`console#3`）、标签快照 | 派出或续做 |
| `seat_released` | `seat`、`attempt`、`status` | 总控退出 |
| `seat_idle` | `seat`、`why`、`waiting`（别的 Agency 排着几张） | 空着的原因变了时记一条，不按轮刷 |

`why` 是：`no_work`（自己的队列空）、`gate`、`login`、`github`、`draining`、`stopped`。
**要不要做借用，以后看一个数**：某席位 `no_work` 同时别的 Agency `waiting > 0` 的累计时长。派活进程没在跑的时间不算空闲（由 `serve_started` 和 `idle`、崩溃后的下一次启动推出）。

`kernel/query.py` 的 `progress()` 给席位和 Run 加同样的字段，都加在末尾、带默认值，SIA 现有的看板不用改。console 项目照样读不到 Kernel 存储（ADR-0006）：它拿 `sia board` 那条路导出的数据；导出什么格式是 console 下一单和 SIA 的事，不在这里定。

## 从今天迁过去

1. **换上新 Kernel，不改配置**：什么都不变。
2. 决定方：`sia project queue console own`；配置里给一个 Claude 席位加 `"agency": "console"`。派活进程自己重读，不用停。
3. **旧的项目单**：现在开着的两张是 #547 和 #561，都没批准、没锁定，它们的来源 Run 都已做完。所以不写迁移命令：决定方在 sia-console 各建一张（抄正文，末尾写“原在 William2333ZZ/sia#547”），旧的留言后关掉。不用 GitHub 的“转移 issue”：会把评论一起带走，而 #547 上那条评论说的是浏览器核实、和它的正文对不上。
4. 万一迁的时候还有已批准、或正在做的旧式项目单（在 SIA 仓库、锁定里写着 `project`）：照旧派、照旧在 SIA 仓库关，只是改用 console 的席位。两种单可以同时有，不需要停下切换。
5. **退回**：删掉 `agency` 和 `queue` 两个键就回到今天；退回旧 Kernel 时这两个键它不认识、会忽略，席位全归 SIA，项目仓库里的单没人接，批准记录原样留着，再换上来接着用。已开工的 Run 照旧用自己开工时的那份 Kernel 做完（ADR-0019）。

## 分几步

每步单独能合，不写新配置就和今天一样；每步都有一条测试守着“没有新配置时，`items.json`、事件、派活次序和上一步一样”。都用假智能体、假 GitHub。

| 步 | 做什么 | 怎么验 | 改哪些 |
|---|---|---|---|
| **1** | **项目自己的队列 + 固定席位**：`Desk`、`queue: own`、`sia approve console#3`、slots 的 `agency`、派活进程定位子、跨仓库前提不误判 | 见下 | 新 `desks`；`workflow_host` `parallel` `projects` `github_channel` `supervisor` `cli` `gates` `triage` `agents` `picking` |
| 2 | 时间线记录：四个事件、Run 状态的标签、`query.progress` | 回放事件能还原每个席位每一段；空闲原因对得上 | `parallel` `query` `records` |
| 3 | 席位登记 + 程序登记：只搬家，行为不变；登录和派活闸按程序分开 | 旧配置翻译前后逐条对照；加一个测试用的第三家假程序，除了它自己的文件和登记，别处一行不改 | 新 `harnesses/` `seats`；`agents` `launcher` `login_check` `plan_usage` `supervisor` 等 |
| 4 | 标签匹配：`needs`、替补、模型按席位 | 挡住一家后新活落到哪个席位 | `seats` `parallel` |
| 5 | `file_issue` 的 `target: "sia"`（要 SIA 一侧配合提示词） | 超过 2 张、给它打标签、SIA 往项目提单都被拒 | `workflow_host` |
| 6 | `Machine` 接口，只有本机 | 全量测试不变 | 新 `machines`；`supervisor` `launcher` |

第 3 步动沙箱启动的代码，是六步里风险最大的，单独一个 PR、单独审。远程机器、借用不在这六步里。

**第 1 步验收**（合并前都要有测试）：

1. SIA 和 console 各有一张 #3：各自批准、派活、关单、标失败、撤批准、留痕、补关，互不影响。
2. console 席位忙、SIA 席位空：console 的第二张等着；反过来也一样。SIA 队列空时选活照常起，不占 console 的席位。
3. 一个位子上不会同时有两个 Run：同时派几张、同时续做几个、派活进程重启接管，都查。
4. console 仓库连不上、登记写错、仓库被删：SIA 照常派活。
5. 项目 Run 的后续单、规格、任务单、分诊建议、并入都落在项目仓库。
6. 上一版 Kernel 的代码读新 Kernel 写过的主目录：`status`、`serve` 不崩，SIA 的单一张没被动。
7. 没有新配置：全量测试零改动。

## 会怎么出错

| 会出什么事 | 怎么防 / 出了怎样 |
|---|---|
| 拿项目的编号去动 SIA 的单（关错、撤错批准） | `Desk` 让写法上拿不到；第 1 步验收第 1、6 条 |
| 退回旧 Kernel 时误读新数据 | 分开存；上面那条编号规矩 |
| 决定方打错：`sia approve 3` 批到 SIA 的 #3 | 不带名字的永远是 SIA 的；回话写明批的是哪个仓库、标题是什么 |
| console 的席位大半天空着 | 定好了先不借。`seat_idle` 记下浪费多少，拿数据再定 |
| 套餐还是一份：console 用多了 SIA 停 | 席位只管并发，不管额度。撞限时两边一起停、到点一起恢复，和今天一样 |
| 一个项目连着失败，按程序计数把 SIA 的 Claude 也停了 | 第 1 步仍合在一起数（更严的一边）。第 3 步改成“程序 + Agency”分开数 |
| 只有一个席位，Run 停在半路等决定方 | 停下的不占位子，别的单接着做；答完再找位子 |
| 配置改错，把 SIA 的席位全给了项目 | 允许，但 `sia status` 和决定方的通知里写明“SIA 没有席位”；要续做的仍能借位做完 |
| 项目改名、删登记，批准记录成了孤儿 | `sia status` 列出来；登记回来就接上。不自动删 |
| 项目仓库从私有改成公开 | 派活进程每小时查一次，公开了就停那张桌子并告诉决定方 |
| 多一张桌子多一份 GitHub 请求 | 只在那个 Agency 有空席位时看，每 60 秒一次，和今天 SIA 的频率一样 |
| 实例编一个编号去打分诊标签（#547 那条评论就像是这样来的） | 第 1 步起，`suggest_label` 的编号必须是这张桌子上真有的；是不是这次 Run 提的照旧只影响谁来批 |

## 没验证的

- `gh issue view --json blockedBy` 在跨仓库前提时给不给仓库名：两个仓库里现在一张带前提的单都没有，看不到真样子。第 1 步动手前建两张试；给不了就改用 GraphQL 查。
- 位子重号的 27 次是按事件回放推出来的，没有在运行时复现。
- sia-console 仓库里没有 SIA 用的标签（`needs-triage` 等），Kernel 现有的“用到就建”应当够用，没在真仓库上试。
- 看护 Agent（ADR-0026）和本记录谁先合，没排过；两边都改 `supervisor`、`cli`。

## 要决定方代理知道的两点

1. **词汇**：`GLOSSARY.md` 写的是“Agency：整个部门，即 SIA 本身”，是用户确认过的；这里把每个项目也叫 Agency，意思变宽了。`GLOSSARY.md` 归 SIA，我没动，要的话请另开一单。
2. **公用池规则是我定的**：没分到席位的项目用公用池，而不是不派。因为“没有新配置时和今天一样”要求如此。

## 附：今天写死“只有两家程序”的地方

`kernel/`，行号对着 `9a95dd8`。标 ★ 的是真会挡住第三家的，其余改个名字或文案就行。

| 位置 | 写死了什么 |
|---|---|
| `agents.py:54、118` | ★ 读结果只有 Claude、Codex 两种格式 |
| `agents.py:154、163` | ★ 额度用完、登录失败的正则按两家的说法写 |
| `agents.py:174–190` | ★ 技能前缀、Codex 专用的说明和提示改写 |
| `agents.py:203–254` | ★ 四个适配类 |
| `agents.py:258` | ★ `INSTANCE_PROGRAM`：程序 → 沙箱里按哪家准备；没有的直接 KeyError |
| `agents.py:260、300` | ★ `OTHER`：替补写死“另一家” |
| `agents.py:261` | `ROLES` 两个角色（不是程序，但 slots 的形状靠它） |
| `agents.py:315` | 给人看的叫法（第一份） |
| `agents.py:326–336` | ★ `_adapter`：四个名字之外拒绝启动 |
| `launcher.py:36、58` | ★ 两家程序本体的位置 |
| `launcher.py:49、61` | ★ 各角色用什么模型，两张表 |
| `launcher.py:70、74` | ★ Codex 的登录文件、偏好设置域 |
| `launcher.py:75` | `PROGRAMS` 两个名字 |
| `launcher.py:181、340` | ★ 放行 Claude Code 本体（对每个实例都放，不分程序） |
| `launcher.py:280` | ★ `Instance.program` 默认 claude-code；编排方案、检查、自己的命令也靠这个默认值 |
| `launcher.py:287、323、327、345、385` | ★ `== "codex"` 的分支：登录目录、上级目录、附加规则 |
| `launcher.py:390` | ★ `_codex_rules` |
| `launcher.py:412、431、432` | ★ 环境变量里两家各自的设置（对每个实例都设 Claude 的） |
| `launcher.py:462–466、479–483` | ★ 续会话留什么、假主目录准备什么 |
| `launcher.py:486、499、512、530、534、538、583` | ★ 各家专用的函数 |
| `launcher.py:576` | ★ 会话编号只认 UUID，第三家不一定是 |
| `supervisor.py:187` | 哪些程序要先校验技能副本 |
| `supervisor.py:189–193` | ★ Codex 没登录就整个 SIA 不启动 |
| `supervisor.py:198、202` | ★ 钥匙串、Codex 登录目录各一个属性 |
| `supervisor.py:814` | ★ 记模型名：只给 Codex 补 |
| `supervisor.py:897` | `_new_instance` 默认 claude-code |
| `supervisor.py:917` | ★ 只给 Claude Code 传登录令牌 |
| `supervisor.py:1000、1074` | ★ 查 `INSTANCE_PROGRAM`，Codex 才给登录目录（两处一样的代码） |
| `supervisor.py:1021、1025–1029` | ★ 收回 Codex 登录；读额度和词元：不是 Codex 就当 Claude |
| `supervisor.py:1098` | ★ 分诊的词元只记 Claude 的 |
| `login_check.py:26` | `REAL` 两个名字 |
| `login_check.py:64` | ★ 该怎么登录：不是 Codex 就当 Claude |
| `login_check.py:79、114、132–137` | ★ 两家各自的自检；别的名字一律当假程序、算通过——第三家会被误判成登录正常 |
| `plan_usage.py:36、37` | `PROGRAM`、`PLAIN` 两张表 |
| `plan_usage.py:56–160` | ★ 两家各自读额度、读词元 |
| `plan_usage.py:228` | ★ 只给两家设调用次数上限；`supervisor.py` 的 `_plan_gate` 查不到就**不设上限**——第三家会没有每 Run 调用上限 |
| `records.py:72、73` | 叫法（第二份）、`NO_DOLLARS` |
| `records.py:143、152、161` | 没记程序的旧记录当 Claude Code（旧数据，保留） |
| `query.py:202、204` | 同上 |
| `publish.py:50、432` | 叫法（第三份） |
| `projects.py:45、593` | `FAKE_PROGRAMS`：不在表里的都当真程序（第三家是安全的一边） |
| `gates.py:1–20、32` | 按程序一道闸，不分账号、不分机器、不分 Agency |
| `claude_login.py 全文` | ★ Claude 专用的登录 |
| `fake_agent.py:18、116、130` | 假件两种格式 |
| `kernel_line.py:85` | 受保护清单里逐个写文件名，新的 `harnesses/` 要加进去 |
| tests/：test_codex、test_gates、test_kernel_switch、test_plan_usage、test_publish、test_projects | 用到两家名字的测试；PINNED，不改，只加 |

`guard/`、`bin/` 里没有；SIA 可改的 `sia/` 里只有一处测试数据提到 Codex，不受影响。
