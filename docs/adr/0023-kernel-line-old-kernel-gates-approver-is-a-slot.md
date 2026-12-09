# ADR-0023：SIA 经受保护的 Kernel Line 改自己的 Kernel；正在运行的旧 Kernel 把关，批准人是一个可以换的位置

状态：**已采用，分期落地**（2026-12-09，决定方代理审过；批准方式按用户的答复改写，见第 5 条）。
第 0 期里不需要用户的部分已经实现但还没有接进正在运行的流程，见“已实现的部分与接入清单”。
依据、逐步流程、漏洞评估和给用户的操作步骤见 `docs/research/kernel-line-design.md`。

## 背景

现在实例只能改 `sia/` 和文档。碰了 Kernel 文件的候选被 `kernel/ownership.py` 的 `problems()` 认出来，
`kernel/version_flow.py` 的 `drive()` 交回一次、再碰就拒绝。Kernel 的改动由 SIA 之外的会话写，决定方代理本地合并、
跑全量、推送、`sia switch-kernel`（ADR-0007 的“内核变更申请”，ADR-0019）。

自举第四步要让实例自己改进 Kernel。难点有两个：不能把自己弄坏，不能给自己松绑。

## 决定

### 1. 一条单独的 Kernel Line，和现有的 SIA Line 不混

- 一次 Run 要么走 SIA Line（改 `sia/` 和文档，照旧），要么走 Kernel Line（只改 Kernel 文件）。两种路径混在一个候选里就拒绝。
  判断用现有的 `ownership.is_kernel()`。
- Kernel Line 的产物不是版本库里的一版，而是 GitHub 上一个目标分支为 `master` 的 PR，来源分支 `kernel/<Run 编号>`。
- 下文的“旧 Kernel”指正在运行的那一份（`kernels.current()`）。候选 Kernel 的代码在人批准之前，**从不在沙箱之外运行**。

### 2. 每一步谁做、用什么凭据

| 步骤 | 谁做 | 凭据 |
|---|---|---|
| 实现区放一份旧 Kernel 的完整源码，实例在里面改、把关方审 | 实例（在现有沙箱里） | 只有模型的登录。没有 GitHub，没有 Kernel 存储 |
| 结束实例，把候选冻结进 Kernel 存储，记下树的指纹 | 旧 Kernel | 无 |
| 静态把关：路径、永不可改清单、测试没被动过、没有新增危险能力 | 旧 Kernel（不运行候选的任何代码） | 无 |
| 全量检查：旧 Kernel 自己那份 `tests/` 跑候选的 `kernel/`；候选 Kernel 跑一遍假 Run；旧 Kernel 读得回候选写下的状态 | 旧 Kernel 启动，在沙箱里跑，不联网 | 无（不给模型登录，不给 GitHub） |
| 推分支、开 PR；PR 正文里的事实由旧 Kernel 写；把候选和摘要交到“等批准” | 旧 Kernel | Kernel 现有的 GitHub 登录（用户本人的账号，管理员） |
| 批准 | **批准人**（第 5 条）：现在是决定方代理，在沙箱之外显式运行一条命令 | 无。批准记在 Kernel 存储里，不经 GitHub |
| 核对批准、合并、取回、再把一次关、滚动换上 | 旧 Kernel（以当时正在运行的那一份为准） | 同上（合并）；换上只动本机的 Kernel 存储 |
| 试用期看护，出问题自动回到上一份好的 | 看护程序（独立的小程序，不属于任何一份候选） | 无 |

### 3. 永不可自改清单由旧 Kernel 把守，候选不检查自己

- 新文件 `kernel/kernel_line.py` 里放两份名单：
  - `ALLOW`：这条 Line 现在允许改的路径。**白名单**，不在里面的一律拒绝。
  - `FROZEN`：永远不许经这条 Line 改的路径。加载时断言 `ALLOW` 和 `FROZEN` 不相交。
- 判定时用的名单和代码，取自正在运行的旧 Kernel 的存储副本（`<主目录>/kernel/kernels/<编号>/`），实例读不到也写不了。
  候选里那份 `kernel_line.py` 不被读取，更不被运行。
- 把两次关：交审之后一次；人批准之后、换上之前，由**当时正在运行**的 Kernel 再来一次（中间可能换过 Kernel、收紧过名单）。
- `FROZEN` 至少包括（全表见说明文档）：
  - 这条 Line 的关口、名单和批准：`kernel/kernel_line.py`、`kernel/kernel_approval.py`、`kernel/kernel_summary.py`、`.github/`；
  - 什么算 Kernel 文件：`kernel/ownership.py`、`kernel/boundaries.py`；
  - 沙箱与写隔离：`kernel/launcher.py`、`kernel/agents.py`、`kernel/own_commands.py`、`kernel/vendor/`；
  - 每 Run 上限与计费、无人值守的保险：`kernel/limits.py`、`kernel/plan_usage.py`、`kernel/supervisor.py`、`kernel/parallel.py`、`kernel/gates.py`；
  - 停机开关：`kernel/supervisor.py`（`stop()`、`stop_switch`）、看护程序；
  - 换版本、回滚、换 Kernel：`kernel/versions.py`、`kernel/version_flow.py`、`kernel/candidate_checks.py`、`kernel/self_check.py`、`kernel/kernels.py`；
  - 凭据与对外：`kernel/claude_login.py`、`kernel/login_check.py`、`kernel/github_channel.py`、`kernel/publish.py`。
    GitHub 上没有硬关口（第 5 条），所以凡是能推送、能合并的代码路径都必须在这份清单里，有一条测试把守；
  - 决定方通道与入口：`kernel/decision.py`、`kernel/cli.py`、`bin/sia`；
  - 守这些底线的测试和它们用到的假件：现有的全部 `tests/`、`kernel/fake_agent.py`；
  - 决定方的决策记录：`docs/adr/` 里 0001–1000 这一段。
- 改 `FROZEN` 里的东西只有老办法：SIA 之外的会话写，决定方代理批准。
- 文件名单拦不住“允许改的文件里的代码，运行时去改别的模块”。所以静态把关还要求：
  允许改的文件不得新增导入、不得新增执行命令、动态执行、写文件、联网这几类调用，不得给别的模块的属性赋值。
  这是启发式的检查，能被有意绕过（见“剩余风险”）。

### 4. 检查被改弱：三种办法叠着用，第一版干脆不许动旧测试

- 只用“测试只增不删”：挡不住留着名字掏空内容、改夹具、加跳过。
- 只用“旧 Kernel 的测试集跑候选”：挡不住候选改假件（`kernel/fake_agent.py`、`FakeGitHub` 都在 `kernel/` 里），
  挡不住候选代码认出自己在被测试时装乖；而且任何正当的行为改动都会让旧测试失败。
- 只用“受保护测试清单”：清单漏了的不受保护；只护测试文件，不护它们导入的东西。
- 决定：
  1. 现有的每个测试文件、夹具和假件，候选里必须逐字节不变（按指纹比）。第一版只许**新加**测试文件。
  2. 全量检查跑的 `tests/` 取自旧 Kernel 的存储副本，不取候选的。候选新加的测试另跑一遍。
  3. 同一环境里先跑“旧测试 × 旧 Kernel”得到基准，再跑“旧测试 × 候选 Kernel”：跑了几项、跳过几项必须一样，全部通过。
  4. 以后放宽到允许改旧测试时：旧 Kernel 在 PR 里单列“这次改了、停用了哪些旧检查”，由人对着这一条批准；
     `FROZEN` 里的测试永远不在此列。

### 5. 批准人是一个可以换的位置；现在是决定方代理，以后可以是换上前的检查

**这是用户的决定。** 原方案是“用户本人在 GitHub 上点批准，靠分支保护和机器人账号保证不可伪造”（现在留在 Considered Options 和说明文档里，作可选的加固）。
决定方代理拿三件要用户定的事去问（升级 GitHub Pro 或公开仓库、建机器人账号、另一位协作者的去留），用户的答复原话：

> “你来代替我批注就好”
>
> “之后我觉得应该 换前检查可以批准”

决定方代理的理解（不是原话）：现在由决定方代理代用户批准 Kernel 的改动，所以不买 Pro、不建机器人账号、不开分支保护；
以后换上前的自动检查本身就算批准。本条按这个理解写。

**不管谁批，三件事必须成立：**

1. 实例和候选 Kernel 没法自己批准。
2. 批准对着的是当初检查通过并冻结的那棵树的指纹。
3. 批准之后树变了，批准作废。

**批准落在哪：** `<主目录>/kernel/state/kernel_line/`（Kernel 存储，实例读不到也写不了；实现在 `kernel/kernel_approval.py`）。

- `pending/<Run>.json`：等批准的候选——指纹、旧 Kernel 写的摘要、各项检查的结果。
- `approvals.jsonl`：只追加。每条写明谁、何时、对哪个指纹、看了什么摘要（摘要原文一起存）、当时各项检查的结果。

**批准人三档**，写在 `<主目录>/kernel/config.json` 的 `"kernel_line": {"approver": …}`。不写、写错都按最严的一档。
换档是放宽权限：配置文件实例够不着，也不在 `ALLOW` 里，只能由决定方代理改。

| 档 | 谁批 | 说明 |
|---|---|---|
| `coordinator`（默认，现在） | 决定方代理显式运行一条命令 | `python3 -m kernel.kernel_approval approve <Run> <指纹前 12 位以上> --home <主目录>`。指纹必须亲手写上，对不上就不记 |
| `shadow` | 仍是决定方代理 | 同时记下“只看检查会不会批”，之后统计两者一致几次（`agreement`） |
| `checks` | 换上前的检查 | 规定的检查全部通过就算批准，同样留痕；缺一项或有一项没过，就退回 `coordinator` 档等人，并说明缺什么 |

为什么 `coordinator` 档用一条命令，而不是在 PR 上做一次审查：PR 是 Kernel 用用户的 GitHub 登录开的，决定方代理用的也是这同一个登录。
GitHub 不许批准自己开的 PR；就算能批，也分不出是代理批的还是 Kernel 自己批的。本机的记录不依赖 GitHub，而且能强制带上指纹。

派活进程不会自己产生 `coordinator` 的批准：写这种批准的函数只有那条命令的入口调用，有一条测试扫描全部 Kernel 源码把守。

**`checks` 档的硬边界**（写在结构里，不靠自觉）：

- 必须全部为真的检查是固定的六项（`kernel_approval.REQUIRED_EVIDENCE`）：静态把关、旧测试跑候选、新加的测试、候选做完一次演练、走过去再走回来、看护程序在位。
- 静态把关是其中一项，所以它只对 `ALLOW` 白名单内的改动生效；碰了 `FROZEN` 的过不了把关，永远不会被自动批准。
- 六项里现在只有静态把关、走过去再走回来、看护程序三样有实现。另外三样没接上之前，就算配置写了 `checks`，结果也是每次都退回 `coordinator`。
- 决定方代理否决过的那棵树，`checks` 档不会再批。

**GitHub 上现在没有硬关口。** 2026-12-09 实测：Kernel 用的是用户本人的登录（管理员，权限含 `repo`、`workflow`），仓库是免费套餐的私有仓库，
分支保护和规则集都开不了。所以 Kernel 手里的凭据可以不经任何人直接合并、直接推 `master`。
这道关完全靠旧 Kernel 的把关代码和 `FROZEN` 守：凡是能推送、能合并的代码都在 `FROZEN` 里。

### 6. 换上后的保险：现有机制不够，补四样

现有的：Kernel 副本都留着；正在做的 Run 用各自开工时的那一份（ADR-0019）；`sia switch-kernel --back` 能回到上一份。

缺的，要补：

1. **没有人看着新 Kernel。** 派活进程用 `kernels.reexec()` 把自己换成新 Kernel；新 Kernel 一启动就崩，派活就此停了，
   没有任何东西自动回去。补：一个独立的看护程序，放在 Kernel 副本之外的固定位置，只由人或外部会话安装。
   - 位置：源码在仓库的 `guard/`（归 Kernel，在 `FROZEN` 里）；运行的是装到 `<主目录>/kernel/guard/` 的那一份拷贝，
     它的状态、告警和日志也在那里。那个位置在 Kernel 存储里，实例读不到也写不了；它不在 `kernels/<编号>/` 之下，换 Kernel 不会换掉它。
   - 它只用 Python 标准库，不导入 `kernel`。由系统的定时任务每分钟运行一次。
   - 当前那份 Kernel 一换，新的那份自动进入试用期（看护程序自己发现，不用 Kernel 告诉它）。
   - 试用期里出这三样事之一就回退：派活进程换成新 Kernel 之后 3 分钟还没起来；心跳 10 分钟没更新；
     新 Kernel 开工的头 3 次结束的 Run 全失败、一次没成。
   - 回退：把当前那份指回“最近一份好的”、结束还在跑的派活进程并从好的那份重新启动、写告警。新 Kernel 开工的 Run 不动。
   - 过试用期：成功 5 次 Run；或者过了 24 小时且至少成功过 1 次。
2. **“上一份”只记一层。** `--back` 连用两次会回到坏的那份。补：单独记“最近一份过了试用期的”，自动回退只回它。
3. **回不回得去没有验证。** 新 Kernel 写的状态旧 Kernel 读不懂时，回去也是坏的。补：全量检查里加“走过去再走回来”；
   第一版不许候选改 `STATE_FORMAT`（`kernel/kernels.py` 本来就在 `FROZEN` 里）。
4. **停机开关依赖当前 Kernel 的命令行。** 新 Kernel 的 `sia stop` 坏了就停不下来。补：看护程序自带一个不经过任何 Kernel 代码的停机办法
   （`python3 <主目录>/kernel/guard stop --home <主目录>`）：按进程号直接结束这个主目录的派活、总控和智能体，现场保留。

回退之后 `master` 上还留着那次合并：旧 Kernel 自动开一个撤销的 PR，Kernel Line 在它被人处理之前不再开工。

### 7. 分期

- **第 0 期（实例还不参与）**：静态把关、批准记录、看护程序、走过去再走回来都做好并接进流程；看护程序装上。
  外部会话自己的 Kernel 改动先走同一个关口（交到“等批准”、决定方代理按指纹批、换上后进试用期），用可信的作者把关口跑顺。
- **第 1 期（最小可行）**：`ALLOW` 只有两类——新加的 Kernel 测试文件；`kernel/query.py`（只读查询接口，SIA 自己的命令要新数据时最常卡在这里）。批准人 `coordinator`。
- **放宽 `ALLOW`**：每次加一类都是放宽权限，由决定方代理决定并记一笔，外部会话改名单（名单文件在 `FROZEN` 里，走不了这条 Line）。
  建议的门槛：上一期连续若干个改动换上后没有被看护程序回退，抽查没有发现绕过把关的写法。
- **从 `coordinator` 走到 `checks`**（用户已经说了方向，时机由决定方代理定）。建议的判据，全部满足才换档：
  1. `checks` 档要的六项检查都真的接上了（现在缺旧测试跑候选、新加的测试、候选演练）；
  2. 先在 `shadow` 档跑：检查的结论和决定方代理的结论连续一致 20 次以上；
  3. 其中至少 3 次是两边都说“不批”。只会说“批”的检查，一致多少次都说明不了什么；真实的否决不够数，就用故意做坏的候选演练补足；
  4. 看护程序的自动回退在正式运行里至少真的成功过一次（故意换上一份启动就崩的 Kernel 来演练）；
  5. 最近 10 个经这条 Line 换上的改动，没有一个被看护程序回退。
  换档之后出现一次“自动批准的改动被回退”，就退回 `shadow` 档重新攒。
- **可选的加固，随时可以做**：升级成“用户本人在 GitHub 上点批准”（分支保护加机器人账号，步骤在说明文档第五节）。
- `FROZEN` 不随分期变。

## 已实现的部分与接入清单（2026-12-09）

已实现，都有测试，**都还没有接进正在运行的流程**：

| 东西 | 在哪 | 测试 |
|---|---|---|
| 名单与静态把关 | `kernel/kernel_line.py`：`ALLOW_EDIT`、`ALLOW_NEW`、`FROZEN`、`PINNED`、`load_rules()`、`gate()` | `tests/test_kernel_line.py` |
| 看护程序 | `guard/logic.py`（判断，纯函数）、`guard/__main__.py`（读文件、动进程的薄壳） | `tests/test_guard.py` |
| 走过去再走回来 | `kernel/roundtrip_check.py`，可独立运行：`python3 -m kernel.roundtrip_check --old <根> --new <根>` | `tests/test_roundtrip_check.py` |
| 批准记录与三档批准人 | `kernel/kernel_approval.py`：`fingerprint()`、`submit()`、`give_verdict()`、`decide()`、`agreement()`、`mode_from()` | `tests/test_kernel_approval.py` |
| 给批准方看的摘要 | `kernel/kernel_summary.py`：`write()`（动了什么、指纹、把关结论现算；实例的话只进最下面的引用块） | `tests/test_kernel_summary.py` |
| 归属登记 | `kernel/ownership.py`：`KERNEL_DIRS` 加了 `guard/`、`.github/`；`KERNEL_VISIBLE` 加了本 ADR 和说明文档 | `tests/test_seed_project.py` |

和设计稿不同的地方：

- 名单分成了四份：允许改的现有文件、允许新建的文件、永不可改、必须逐字节不变（现有测试、夹具和假件）。
- 新加的测试文件只查“只导入标准库、`kernel`、`tests`”，不查危险调用：测试本来就要开文件、起进程，而且在沙箱里跑。
- 看护程序回退时不结束新 Kernel 开工的 Run，只在告警里说明；要全部停下由人用硬停机。

接入点（别的会话正在改这些文件，这一轮一行没动；等它们合并后再接）：

1. **已接（`tests/test_heartbeat.py`）。** `kernel/parallel.py` 的派活循环每一轮更新一次 `<主目录>/kernel/state/dispatcher-heartbeat` 的修改时间，
   正常停下（`sia stop`、做完）时删掉它；被杀掉或崩掉时文件留着，看护程序过一阵就看得出来。
   没接的：不并行时走的 `kernel/workflow_host.py` 那条派活路不写心跳（没有文件，看护程序就不看心跳）。
2. `kernel/version_flow.py`（或新的 Kernel Line 流程）：按 Order 分流到 Kernel Line；实现区用 Kernel 存储副本的完整拷贝；
   冻结候选时只带 `kernel_line.files()` 列出的文件；调用 `kernel_line.gate(正在运行的那份的根, 候选)`；
   在沙箱里调用 `roundtrip_check.check()`（它现在不自带沙箱）。
3. `kernel/github_channel.py`：推 `kernel/<Run>` 分支、对 `master` 开 PR 和合并（现在只对 `sia-live` 做）。
4. `kernel/decision.py`：Run 停在“等批准”，派活循环定时用 `kernel_approval.decide()` 看结果；看护程序的告警进决定方的待办（现在只写 `<主目录>/kernel/guard/ALERT.md`）。
5. 配置读取（`kernel/limits.py`）：`kernel_line` 一节——批准人档位（现在由 `kernel_approval.mode_from()` 从原始配置里读，等接入时挪过去）、每天最多开几个 Kernel Line 的 PR。
   `kernel/cli.py`：`sia approve-kernel` / `sia reject-kernel` 子命令，转到 `kernel_approval` 现有的命令行入口。
6. `kernel/kernels.py`：`sia switch-kernel` 的输出里说明试用期；`--back` 之外加“回到最近一份好的”（读看护程序的 `state.json`）。
7. `kernel/candidate_checks.py` 的同类检查器：旧测试 × 候选 Kernel 的全量跑法（基准对比）还没做，等“全量在沙箱里能过多少”的实测。
8. 安装：`python3 guard install --home <主目录>`，再加载定时任务（改系统设置，由人或外部会话做；`guard launchd` 只打印配置）。
   `.github/CODEOWNERS` 等用户定了仓库设置再加。

## 为什么

- **候选不能检查自己**：候选可以把检查改成永远通过。旧 Kernel 是人已经批准过的代码，在实例够不着的地方，由它来查才算数。
- **白名单而不是黑名单**：Kernel 里新加的文件、没想到的文件，默认不许动。漏了一项的后果是“多等一次人工”，而不是“多一个口子”。
- **批准对着指纹**：谁来批可以换，批的是哪棵树不能含糊。指纹把“检查过的、批准的、换上的”钉成同一棵树。
- **批准人做成可换的位置**：用户要的方向是从“人批”走到“检查批”。位置固定、档位写在实例够不着的配置里，换档就是改一个值，不用重做流程。
- **不许动旧测试**：这是“测试只增不删”最简单也最硬的形式，按指纹比，不需要判断。代价是要改旧测试的活第一版走不了这条 Line。
- **规矩落在结构里**（ADR-0013）：名单、指纹、分支保护、凭据的权限，都不靠写给实例的文字。

## Considered Options

- **让候选 Kernel 跑自己的全量检查，通过就换**：否决，候选自己检查自己。
- **用户本人在 GitHub 上点批准，分支保护加机器人账号保证不可伪造**（本 ADR 的原方案）：没有采用，是用户的决定（原话见第 5 条）。
  它要花钱（GitHub Pro）或公开仓库，还要用户每次去点。保留为可选的加固，做法在说明文档第五节。
- **决定方代理在 PR 上做一次审查来批准**：否决，理由见第 5 条（同一个 GitHub 登录，批不了也分不出）。
- **全量检查放在 GitHub Actions 的托管机器上跑**：留作第二道，不作第一版的主办法。
  好处是真的不在本机；坏处是私有仓库的 macOS 分钟数很贵，而且 GitHub 连不上时整条 Line 停摆。
  本机沙箱里跑不通全量时（要先实测，见说明文档），改用它。

## 后果

- 用户不用为每个 Kernel 改动做任何事。决定方代理每次要看摘要、按指纹运行一条命令。
- 外部会话的 Kernel 改动也要交到“等批准”、按指纹批。直接推 `master` 在技术上仍然做得到，靠约定不这么做。
- 走 Kernel Line 的实例看得到 Kernel 的全部源码，包括沙箱规则。以后的隐藏考题不能放在仓库里。
- 第一版很窄：要改现有测试、要改 `FROZEN` 的活，仍然走外部会话。

## 剩余风险（这套设计防不住的）

1. **GitHub 上没有硬关口。** Kernel 手里是管理员登录，能不经任何人合并、推 `master`。挡在前面的只有旧 Kernel 的把关代码和 `FROZEN`；这两样有漏洞，就没有第二道。
2. **批准人不是人。** 决定方代理是 AI 会话，和实例是同一类模型，可能和它们犯同样的错、被同样的话说服。它看的摘要由旧 Kernel 写，事实可信，意图没有人担保。
3. **`checks` 档下，检查代码的漏洞就是全部的漏洞。** 没有任何人再看一眼。
4. 沙箱之外、以用户系统身份运行的任何程序，都能运行那条批准命令或直接写批准记录。实例做不到；已经换上的 Kernel、别的外部会话做得到。
5. 候选代码认出自己在被测试、在试用期，装作正常，之后才作恶。任何基于测试的办法都防不住，只能靠窄名单和审查。
6. 一旦恶意的 Kernel 被批准并换上，它在沙箱之外运行：能关掉看护程序、读钥匙串、改自己、给以后的改动写批准。此后的保险都不作数。
7. 静态的“不得新增危险能力”检查是启发式的，刻意混淆能绕过；它也拦不住经别的模块的可变对象（列表、字典）做手脚。
8. 旧 Kernel 自己的把关代码有漏洞时，名单形同虚设。
9. 沙箱被攻破（实例逃出来）不在这份设计的防守范围内，那是 ADR-0006 的事。
10. 用户的 GitHub 账号被盗；另一位协作者（xshi0035）有推送权，他是否该留着还没有定。
