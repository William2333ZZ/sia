# SIA 操作指南（中文）

这份指南原来是仓库首页 `README.md`；英文首页见 [../README.md](../README.md)。

SIA 是一个由多个 Agent 程序（Claude Code、Codex、OpenCode）协作的 Agency：人下 Order，它按一条 Line 做完，交出 Deliverable。
受保护的 Kernel 负责派活、沙箱、上限、记录和合并；Agent 只在沙箱里干活，改不到 Kernel。
一条 Line 由若干 Station 按 Workflow 连成，常见的是“实现 → 审查 → 检查 → 合并”。
SIA 可以改进它自己（改 `sia/` 下的可改部分，由 Kernel 检查后换上新版本），也可以给登记过的外部项目干活。
外部项目可以带自己的 Line 包，定义自己的 Station 和检查；第一条是“安卓应用转鸿蒙”，已在一台 Linux 服务器上做完过真实的 Order。

想给自己的项目搭一条 Line，直接读 [build-your-own-line.md](build-your-own-line.md)。

## 词汇

| 词 | 意思 |
|---|---|
| Agency | 整个部门，即 SIA。一个 Kernel 可以带多个 Agency：SIA 自己，以及每个登记的外部项目 |
| Line（产线） | 接收一个 Order、产出一个 Deliverable 的流水线：若干 Station 用 Workflow 连起来 |
| Station | 可复用的一站：职责和合格标准、谁来做（Agent 或 Kernel）、要什么输入、交什么输出 |
| Workflow | Station 的先后顺序；审查不通过退回哪一站、最多退几次 |
| Agent | 在 Station 上干活的程序实例：Claude Code、Codex 或 OpenCode |
| Kernel | 所有 Line 共用的底座：沙箱、排队、上限、记录、检查、合并、退回。Line 和 Agent 都改不了它 |
| Order | 交给 Line 的一个需求。GitHub 上的一张 issue，或本地队列里的一张单 |
| Deliverable | Line 交付的结果。给外部项目干活时，就是合并进项目目标分支的改动 |
| Run | 一个 Order 在一条 Line 上走一遍 |
| Capacity | 某一家程序的额度。同时能跑几个 Run 由内核配置的 `parallel_attempts` 定 |

另有两个身份词：决定方（SIA 之外批准 Order、回答问题、叫停的一方）；动手方 / 把关方（Kernel 只认的两个沙箱身份，
配置里写作 `implementer` / `reviewer`）。完整词汇见 `GLOSSARY.md`。

## 各部分怎么拼在一起

```text
Kernel（kernel/、bin/sia、guard/）    受保护。派活、沙箱、上限、记录、检查、合并。Agent 写不到
SIA 可改部分（sia/）                  编排：怎样带着 Agent 走完一条 Line、提示词、Station 库。
                                      由 Kernel 存成一个个版本，检查通过才换上，可以退回
Line 包（<某个仓库>/line/）           一条具体的 Line：定义、角色提示词、自己的 Station、脚本。
                                      决定方用 sia line install 装进 Kernel 的存储，装了才生效
项目（登记在内核配置的 projects 里）  Line 干活的对象：一个仓库、一个目标分支、一条检查命令
SIA 主目录（--home）                  一次部署的全部状态：kernel/config.json、记录、各版本、Run 的现场
```

- 分支：`master` 是 Kernel；`sia-live` 的每个提交是一整份“Kernel 加 SIA 可改部分”，SIA 自己的文档（`docs/`、`GLOSSARY.md`）也只在这个分支上。
- 一次项目 Run 的顺序：Kernel 取项目的副本放进现场 → 按 Line 的 Station 依次调 Agent → 把关方在审查副本上审 →
  Kernel 在沙箱里跑项目登记的检查命令 → 通过才合并进目标分支。检查没过或合并冲突会交回动手方，有次数上限。
- 内核配置只有决定方能写。Line 包定站、顺序、提示词、脚本；上限、沙箱看得到什么、哪条命令当检查，都由内核配置定，包里写了也不看。

## 在哪里跑

| | macOS | Linux |
|---|---|---|
| 沙箱 | `sandbox-exec` | `bwrap`（要有 `/usr/bin/bwrap`，没有就不启动） |
| 能用的程序 | Claude Code、Codex | OpenCode（Linux 上目前只能用它） |
| Order 队列 | GitHub issue（`github.kind` 写 `gh`） | 本地队列（`github.kind` 写 `local`），不连 GitHub |
| Agent 的网络 | 经本机代理 `127.0.0.1:7890` 上网，本机其他端口不通 | 不给网。模型请求经 Kernel 在沙箱外转发，密钥不进沙箱 |
| 看护程序（guard） | 由 `launchd` 每分钟跑一次 | 没有安装办法，出问题要人看 |
| Kernel Line（SIA 改 Kernel） | 可以开 | 不能用 |

## 快速开始一：macOS，GitHub 队列

前提：Claude Code 装在 `~/.local/bin/claude`；`gh` 已登录；本机代理开在 `127.0.0.1:7890`（Kernel 里写死的地址）；用 Codex 的话还要装好 Codex。

1. 取代码，建主目录，写内核配置 `<home>/kernel/config.json`：

```json
{
  "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 60},
  "agent": {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]},
  "parallel_attempts": 2,
  "github": {"kind": "gh", "repo": "<owner>/<repo>"},
  "decision_maker": {"kind": "cli"}
}
```

2. 用户本人运行一次，给 Claude 实例存专用登录（令牌不显示）。没有它时实例读得到钥匙串，给外部项目干活的 Run 会被拒绝开工：

```bash
python3 <repo>/bin/sia --home <home> claude-login
```

3. 在 GitHub 仓库里开一张 issue 当 Order，然后批准、开工：

```bash
python3 <repo>/bin/sia --home <home> approve <issue 编号>
python3 <repo>/bin/sia --home <home> serve
```

用到 Codex 而还没做专用登录时，`sia` 会拒绝启动并打印要运行的那条登录命令。

## 快速开始二：Linux，本地队列加 OpenCode

前提：`python3`（3.10 够用）、`git`、`/usr/bin/bwrap`、一个 OpenCode 程序、一个 `https://` 的模型网关和它的密钥。

1. 取一份 `sia-live` 分支上的提交（Kernel 和 `sia/` 都在里面）。第一次 Run 会把这份代码里的 `sia/` 存成第 1 版。
2. 建主目录，放模型密钥：`<home>/kernel/model.key`，一行、权限 600、属于自己。密钥由用户本人放。
3. 写 `<home>/kernel/config.json`（`chmod 600`）：

```json
{
  "limits": {"per_attempt_usd": 5, "per_attempt_minutes": 120},
  "call_timeout_seconds": 2400,
  "agent": {"slots": [{"implementer": "opencode", "reviewer": "opencode"}]},
  "parallel_attempts": 2,
  "opencode": {
    "binary": "<opencode 程序的绝对路径>",
    "provider": "gateway",
    "model": "<model>",
    "base_url": "https://<gateway-url>",
    "api": "responses",
    "key_file": "<home>/kernel/model.key",
    "limits": {"per_call": 1000000, "per_run": 5000000, "per_day": 20000000}
  },
  "sandbox_read": ["<opencode 所在目录>", "<项目的构建工具目录>"],
  "github": {"kind": "local"},
  "decision_maker": {"kind": "cli"}
}
```

4. 接上项目（登记、把项目目录的提交推进 Kernel 的本机仓库、装 Line 包并让这个项目走它）、开单、批准、开工
（细节和每一步的坑见 [build-your-own-line.md](build-your-own-line.md)）：

```bash
python3 <repo>/bin/sia --home <home> project onboard <本机的项目目录> --check "<检查命令>" --line <含 line/ 的目录> --dry-run
python3 <repo>/bin/sia --home <home> project onboard <本机的项目目录> --check "<检查命令>" --line <含 line/ 的目录>
python3 <repo>/bin/sia --home <home> order add --project <项目名> --title "<标题>" --body-file <正文文件>
python3 <repo>/bin/sia --home <home> approve <编号>
python3 <repo>/bin/sia --home <home> serve
```

第一行只说会做什么，第二行真的做，最后说第一张单怎么开；再运行一次什么都不改。手动做是 `project add`、`line install`、`project line <项目名> <Line 的名字>`。`parallel_attempts` 写 1 时 `serve` 做完就退出；写 2 或更大才常驻等新的批准。

## 决定方每天用的命令

所有命令都是 `python3 <repo>/bin/sia --home <home> <命令>`；也可以设环境变量 `SIA_HOME` 省掉 `--home`。
退出状态：0 完成，1 失败，2 被拒绝，3 停在半路。

| 命令 | 做什么 |
|---|---|
| `status` | 大白话摘要：每个 Run 的状态、排队、暂停的闸、项目、OpenCode 今天用的词元 |
| `inbox` | 所有等你回答或批准的事项 |
| `answer <项> "<回答>"` / `accept <项>` / `reject <项> "<原因>"` | 答复 `inbox` 里的一项；答完用 `resume` 让 Run 接着做 |
| `approve <编号>...` | 批准并锁定 Order。SIA 的写编号；项目自己队列的写 `<项目名>#<编号>` |
| `order add --project <名> --title "…" --body-file <文件>` | 本地队列开单（开出来还没批准）；`order list` 看单 |
| `serve` | 持续做已批准的 Order；`--until-idle` 做完就停 |
| `run "<需求>"` | 只做一次，做完或停下才返回 |
| `stop` | 叫停正在做的全部 Run（现场保留） |
| `resume [第几次]` | 续做停在半路的 Run；不写编号就是全部能续的 |
| `abandon [第几次]` | 放弃停在半路的 Run（现场保留） |
| `unpause` | 某家程序连续没做成被暂停派活，看过原因后恢复 |
| `project onboard <所有者/仓库 或 目录>` | 一条命令接上一个项目：查仓库、登记、分队列和席位、装 Line、建标签，说第一张单怎么开；`--dry-run` 只说不做 |
| `project add / list / queue / goal / line` | 登记外部项目、列出、定它的单提在哪、写它的目标、定它走哪条 Line |
| `line install <目录>` / `line list` / `line back <名字>` | 装 Line 包、列出、回到上一份 |
| `switch-kernel <标签或提交> [--repo <仓库>]` | 换 Kernel：新开工的 Run 用新的，正在做的照旧做完；`--back` 回上一份 |
| `switch-sia <提交或标签> [--repo <仓库>]` | 把 SIA 可改部分换成那个提交里的版本（先过检查；有 Run 在进行时拒绝）；`--back` 回上一版 |
| `rollback <版本号>` | 把 SIA 的运行版本退回任一旧版本 |
| `publish` | 把还没发到 GitHub 的记录马上发出去 |
| `kernel-pending` / `approve-kernel` / `reject-kernel` | Kernel Line：看、批准、否掉 SIA 对 Kernel 的改动 |
| `triage` / `keeper report` | 分诊 Agent、看护 Agent 做过什么 |

不在上面的词（例如 `sia lines`）是 SIA 自己的命令，由运行版本在沙箱里执行。

## 安全模型

- **沙箱**：每个 Agent 都在沙箱里。动手方只能写现场的 `impl/`，把关方只能写 `review/`；用户主目录、别的用户目录、登录凭据的位置读不到。
- **Agent 碰不到的**：Kernel 的代码和存储（`<home>/kernel/`：配置、记录、各版本、装好的 Line 包、模型密钥）；项目仓库的推送和合并（只有 Kernel 做）。
- **Linux 更严**：沙箱没有网络；OpenCode 的模型请求经 Kernel 转发，转发处换上真密钥并数词元，到上限就不再转发。
- **改动必须审过才合并**：把关方在 Kernel 准备的审查副本上审；Kernel 核对要合并的那一份就是审过的那一份，再跑检查命令。
- **上限**：每个 Run 的时长、单次调用的超时、每家程序的调用次数、OpenCode 的词元（每次调用、每个 Run、每天）。到了就停，不会悄悄超。
- **叫停和退回**：`sia stop` 随时叫停；SIA 的版本、Kernel、Line 包都保留旧的，分别用 `rollback` / `switch-sia --back`、`switch-kernel --back`、`line back` 回去。
- **看护程序（guard）**：独立于 Kernel 的小程序。新 Kernel 换上后进入试用期，派活进程起不来或心跳停了，自动换回最近一份好的并告警。目前只有 macOS 的安装办法。
- **记录**：所有 Run（成、败、叫停、放弃）都记在 `<home>/kernel/records/events.jsonl`，只追加。

## 去哪看细节

| 想知道 | 看 |
|---|---|
| 给自己的项目搭一条 Line | [build-your-own-line.md](build-your-own-line.md) |
| 词汇 | `sia-live` 分支的 `GLOSSARY.md` |
| 产品说明、现在做到哪了 | `sia-live` 分支的 `docs/product.md` |
| Line 定义的写法（`sia lines check`） | `sia-live` 分支的 `docs/line-designer.md` |
| Order 草稿的格式（SIA 自己的 Line 用） | `sia-live` 分支的 `docs/order-format.md` |
| 为什么这样设计 | `docs/adr/`：0006 沙箱、0007 Kernel 边界、0016 并行、0023 Kernel Line、0025 外部项目、0027 Agency 与席位、0030 Linux 和 Line 包 |
| 每条命令的参数 | `python3 bin/sia --home <home> <命令> --help`，或 `kernel/cli.py` |
| 配置项的精确规则 | `kernel/limits.py`、`kernel/agents.py`、`kernel/launcher.py`、`kernel/projects.py`、`kernel/candidate_checks.py` |

读 `sia-live` 上的文件不用切分支：`git show origin/sia-live:docs/product.md`。
