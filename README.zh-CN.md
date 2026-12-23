# SIA

[English](README.md) · 简体中文

**写下你要的改动，SIA 替你做完、测过、合并：一个编程 agent 动手写，另一个 agent 审查，合并之前 SIA 自己再跑一遍你的测试。**

它就跑在你自己的 Mac 上，不用部署任何服务。没有你的批准，什么都不会开始。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-dark.webp">
  <img src="docs/assets/demo-light.webp" width="760" alt="SIA 的网页，显示一条请求“加一个 --version 参数”的全过程。你：Order，已批准。一个 agent：Implement，3 秒完成。另一个 agent：Review，3 秒通过。SIA 的 Kernel：Check，1 秒通过；然后 Deliver，完成。旁边显示没有事情在等你处理。">
</picture>

<sub>跑完下面的演示后，SIA 网页的一部分。演示里的两个 agent 是按脚本执行的，沙箱、测试和合并都是真的。</sub>

## 先试一下

```bash
git clone https://github.com/William2333ZZ/sia.git
cd sia
bin/sia demo
```

不用注册账号，不用 Docker，也不用模型。大约 10 秒跑完。你只需要一台 Mac，装有 `git` 和 [Python 3.10 或更新的版本](#你需要准备什么)。

演示会在一个新的临时文件夹里建一个小项目，请你批准一条请求。接着你会看到每一步依次通过、合并后的改动，以及一条把这些全部删掉的命令。如果装了 [Node.js](https://nodejs.org) 22 或更新的版本，它还会问你要不要在浏览器里打开上面那个网页。这个网页是 [SIA console](https://github.com/William2333ZZ/sia-console)，第一次打开时从 GitHub 下载，只在这台电脑上运行。

## 它怎么工作

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/line-dark.webp">
  <img src="docs/assets/line-light.webp" width="1110" alt="默认的 Line，一共五步。你写下一条 Order 并批准它。一个 agent 在沙箱里、在项目的副本上实现它。另一个 agent 审查做好的改动，但不能修改它。SIA 的 Kernel 对即将合并的内容运行项目自己的检查。SIA 的 Kernel 交付。审查或检查没通过，就退回 Implement。">
</picture>

<sub>SIA 的网页画出来的步骤，这里是演示用的那个项目。</sub>

一条写下来的请求叫 **Order**。批准之后它的文字就锁定了，agent 照着做的就是你读过的那份。**Kernel** 是 SIA 里负责启动 agent、运行检查和合并的部分，任何 agent 都改不了它。一条 Order 从头到尾走一遍这些步骤，叫一次 **Run**。动手改代码的 agent 叫实现者，评判改动的 agent 叫审查者。

- agent 遇到要你拿主意的事会来问。用 `sia inbox` 看问题，这次 Run 会等你回答。
- 审查或检查没通过，活就退回给实现者。退回两次之后还是不过，这次 Run 就以失败结束，什么也不交付。
- 如果项目在 GitHub 上，最后一步是开一个 pull request，合不合并由你决定。
- 项目可以有自己的步骤，比如动手之前先写计划。见[给你的项目做一条 Line](docs/build-your-own-line.md)。

## SIA 有什么不同

下面每一条都能在代码里查到。

- **测试说了算。** 你的测试命令由 Kernel 亲自运行，跑的正是审查者通过的那一份文件。命令写在 Kernel 的设置里，所以没有哪个 agent、哪条 Order 能改掉它或跳过它（[ADR-0025](docs/adr/README.md#adr-0025-runs-for-registered-projects)）。不过测试本身是你项目里的文件，agent 可以改。怎么防，见[沙箱拦不住什么](SECURITY.md#what-it-does-not-stop)。

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/back-dark.webp">
    <img src="docs/assets/back-light.webp" width="1110" alt="SIA 网页上的一次 Run：Order 已批准，Implement 去了 2 次后完成，Review 去了 2 次后通过，Check 去了 2 次后通过，Deliver 完成。一条箭头从 Check 指回 Implement，写着：退回 Implement 一次。">
  </picture>

  <sub>一个虚构项目上的一次 Run，agent 按脚本执行。第一版改动两个 agent 都放行了，测试没过，Kernel 把它退了回去。</sub>

- **没有 agent 审查自己的活。** 审查者在另一个沙箱里运行。它拿到的是做好的改动，看不到实现者的计划、笔记和提交说明，也不能修改这份改动（[kernel/review_copy.py](kernel/review_copy.py)）。
- **agent 不推代码。** `sia start` 给 agent 准备的登录碰不到你的 GitHub 账号。推代码的是 Kernel，而且要先通过它自己的检查（[SECURITY.md](SECURITY.md#what-the-sandbox-stops)）。
- **它会改进自己，你随时能退回去。** SIA 的提示词和步骤顺序也是代码，Run 可以修改它们。每出一个新版本，Kernel 都会先测试，再让它完成一次小改动，证明它还能干活。旧版本全都留着，用 `sia rollback <version>` 就能回去。到 2026 年 12 月 22 日，各次 Run 已经往 SIA 自己身上合并了 [264 个 pull request](https://github.com/William2333ZZ/sia/pulls?q=is%3Apr+is%3Amerged+base%3Asia-live)。
- **它能自己找下一件事做。** 队列空了，SIA 可以朝着你写下的目标起草下一批 Order。这个功能默认关闭。打开之后每条 Order 仍然由你批准，除非你把自动批准也打开（[ADR-0024](docs/adr/README.md#adr-0024-sia-picks-its-own-work-when-idle)）。
- **不用部署任何东西。** SIA 只要 Python 和一个文件夹。没有数据库，没有网络服务，也没有要装的依赖包（[tests/test_boundaries.py](tests/test_boundaries.py)）。

## 你需要准备什么

| 想做的事 | 需要 |
|---|---|
| 跑演示 | macOS、`git`，以及装在个人文件夹之外的 Python 3.10 或更新的版本，比如用 [Homebrew](https://brew.sh) 装的。macOS 自带的 Python 太旧。 |
| 在浏览器里看 | 再加 Node.js 22 或更新的版本 |
| 用在自己的项目上 | 再加 [Claude Code](https://claude.com/claude-code) 和 Claude 订阅，因为 Run 用的是你的订阅额度。项目得是 git 仓库，并且有一条能测试它的命令。 |
| 在 GitHub 上收到 pull request | 再加已经登录的 `gh`。仓库必须是私有的。 |
| 在 Linux 上运行 | Linux 支持还是[实验性的](docs/operator-guide.md#linux)：SIA 还没有在真正的 Linux 机器上跑过。 |

## 用在你自己的项目上

还是在刚才克隆下来的文件夹里，写上你项目的位置：

```bash
bin/sia start ~/code/my-app
```

`sia start` 一次只问一个问题，动任何东西之前都会先问你。它会建一个 SIA 自己的文件夹 `~/sia-home`，在浏览器里打开 Claude 的登录页，给 agent 办一个登录，再把你的测试命令试跑一次。SIA 在自己的副本上干活，从不往你的文件夹里写东西。想停就回答 `n`，它会给出一条命令，下次从停下的地方接着来。每一步的说明见[操作手册](docs/operator-guide.md#what-sia-start-does)。

然后写你的第一条 Order。在同一个文件夹里新建 `order.md`，写清楚改什么、改哪里、怎样算做完。agent 能看到的只有这段文字和项目本身。接着运行：

```bash
export SIA_HOME="$HOME/sia-home"
alias sia="python3 '$PWD/bin/sia'"
sia order add --project my-app --title "Add a --version flag" --body-file order.md
sia approve 1
sia serve --until-idle
git -C ~/code/my-app pull --no-rebase --no-edit "$SIA_HOME/kernel/state/projects/my-app/local.git" main
```

- 前两行让这个终端认得 `sia` 这条命令。
- `sia serve` 开始干活，`sia status` 告诉你结果。想在浏览器里看，就在同一个文件夹里另开一个终端，运行 `bin/sia open`。
- 最后一行把合并好的改动从 SIA 的副本拿到你的文件夹里。
- 想收 pull request 的话，见 [GitHub 上的 Order](docs/operator-guide.md#orders-on-github)。

## 安全限制

- 每个 agent 都在操作系统的沙箱里运行。除了一小份列明的路径，它读不了你的个人文件夹，也只能往自己的文件夹里写。在 macOS 上它能上网，所以它读得到的东西，也就发得出去。沙箱拦得住什么、拦不住什么，见 [SECURITY.md](SECURITY.md)。
- 每次 Run 到了你设的时间上限或花费上限就停，每次调用 agent 最长 30 分钟，每种 agent 程序在一次 Run 里最多调用 80 次。连续 5 次 Run 失败之后，新的活会一直等到你运行 `sia unpause`。
- 只有你能放宽限制：要么亲手改 `$SIA_HOME/kernel/config.json`，要么批准一次对 Kernel 的改动。agent 碰不到这个文件，Order、Line 包和 SIA 自己的代码里写什么都改不了它。
- 在 GitHub 上，SIA 开完 pull request 就停。只有你设置了 [`merge_projects`](docs/operator-guide.md#config)，它才会自己合并。
- 下面这些都默认关闭，要你在那个文件里打开：自己找活干，能替你做决定的 keeper 和 triage 两个 agent，以及对 Kernel 本身的改动。
- `sia stop` 会停下所有 Run，做到一半的活都留着。

## 该用 SIA、LoopForge，还是直接用编程 agent？

**直接用编程 agent**，比如 Claude Code，适合边聊边摸索、随时纠正方向的活。它还能在编辑器里用，也支持 Linux 和 Windows。SIA 不是来取代它的：干活的还是它，SIA 管的是你不在旁边盯着时该发生的事。其中一部分你也可以自己搭，用[审查 agent](https://code.claude.com/docs/en/sub-agents)、[hooks](https://code.claude.com/docs/en/hooks) 和[给 shell 命令用的沙箱](https://code.claude.com/docs/en/sandboxing)，这个沙箱要你自己打开。

**[LoopForge](https://github.com/Tencent/LoopForge)** 更适合团队，也更适合想自己画工作流、在中间安排人来审批，或者要在 Linux 上运行的人。它的功能比 SIA 多得多，在 GitHub 上关注它的人也多得多。

**SIA** 适合一个人用一台 Mac：把请求写下来交出去，拿回来的改动已经过了第二个 agent 的审查和项目自己的测试，而且什么服务都不用部署。

| | LoopForge | SIA |
|---|---|---|
| 开始使用 | [Docker 和 Python 3][lf-start]。脚本会启动数据库和网络服务，你再注册一个账号 | `git` 和 Python。没有服务，也不用账号 |
| 没有模型时能试什么 | [一条由脚本和审批组成的工作流][lf-demo] | 一条完整的请求，从批准到合并，agent 按脚本执行 |
| 可用的 agent 程序 | [十种][lf-agents]，从 Claude Code、Codex 到 Kimi Code 和 Pi | Claude Code。多做一些设置，在 Mac 上还能用 Codex、MiniMax Code 或 Cursor，在 Linux 上能用 OpenCode |
| 自己的工作流 | [可视化设计器][lf-designer]，有脚本、审批和四条自带的工作流可以起步 | 自己写 JSON 文件，没有设计器 |
| 由第二个 agent 审查 | [自带的工作流里有][lf-steps] | 每次都有 |
| 你的测试 | 自带的工作流里[由 agent 运行][lf-steps]。你可以加上不靠 agent 的[脚本步骤][lf-script]或[命令检查][lf-check] | 每次合并之前由 Kernel 运行 |
| 谁来推代码 | agent，[聊天里][lf-chat]和[自带的工作流里][lf-steps]都是 | Kernel。agent 没有 GitHub 登录 |
| 你的审批 | 工作流的[任何一步][lf-gate] | 开工之前，以及 GitHub 上的 pull request |
| 沙箱 | [Docker 容器][lf-sandbox]，或者你自己的机器 | 操作系统自带的沙箱 |
| 使用的人 | [一个团队][lf-team]，有账号、项目和成员 | 一个人，一台电脑 |
| 能连接 | [GitHub、GitLab 等 Git 平台][lf-git]，以及[企业微信、飞书和钉钉里的聊天][lf-chats] | GitHub 的 issue 和 pull request |
| 花费 | [token 和费用报表][lf-cost] | 每次 Run 有上限，能看到订阅额度用了多少。没有报表 |
| 自我改进 | 打开之后，根据以往的运行[改写角色的提示词和规则][lf-better]，先在一部分任务上试，可以回退 | 用 Order 修改自己的代码和提示词，经过同样的审查和测试，可以回退 |
| 运行环境 | [Linux 和 macOS][lf-start] | macOS。Linux 还是实验性的 |

<sub>核对于 2026 年 12 月 23 日，对照的是 LoopForge 0.4.6，提交 [`86bcbcd`](https://github.com/Tencent/LoopForge/tree/86bcbcd7cc033f259ff92d69694b8f1561e48445)。每个链接都指向所依据的那一行。两者都免费，都用 MIT 许可证。如果有写错或过时的地方，请[提一个 issue](https://github.com/William2333ZZ/sia/issues)。</sub>

[lf-start]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L73-L93
[lf-demo]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L97-L103
[lf-agents]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L39
[lf-designer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L185
[lf-steps]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L9
[lf-script]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L164
[lf-check]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/domain/workflow.go#L10-L20
[lf-chat]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L7
[lf-gate]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L165
[lf-sandbox]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L69
[lf-team]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L192
[lf-git]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L95
[lf-chats]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/deployment.md?plain=1#L273
[lf-cost]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L190
[lf-better]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/rsi-workbench.md?plain=1#L3

## 常见问题

**要花多少钱？**
SIA 免费。Run 用的是你的 Claude 订阅，和 Claude Code 一样。用 `sia status` 能看到订阅额度用了多少。

**它会弄坏我的项目吗？**
SIA 从不往你的文件夹里写东西。改动先放在 SIA 的副本里，等你自己拉过来；或者放在 pull request 里，等你合并。

**我的代码会发到哪里？**
发给你所用 agent 背后的模型服务，和你直接用 Claude Code 时一样。SIA 没有自己的服务器。

**什么样的项目能用？**
只要有一条测试命令，全部正常时退出码为 0，就能用。这条命令只会拿到 git 里保存的文件，所以不能指望现成的 `node_modules` 文件夹或 Python 虚拟环境。见[关于检查命令](docs/operator-guide.md#set-up-by-hand)。

**终端要一直开着吗？**
不用。`sia service install` 会让 SIA 在崩溃或重启之后继续运行。见[让它一直运行](docs/operator-guide.md#keep-it-running)。

**它做到什么程度了？**
还很年轻。最新的发布版本是 `v0.2.0`，本页写的是 `master` 上的代码，可能比发布版本新。有些提示信息还是中文，大多来自 SIA 自己会修改的那部分，其余的都是英文。操作手册等其他文档目前只有英文版。

**怎么升级，怎么卸载？**
见[升级](docs/operator-guide.md#upgrade)和[卸载 SIA](docs/operator-guide.md#remove-sia)。

## 接下来读什么

| 想做的事 | 去读 |
|---|---|
| 日常使用 SIA：术语、命令、设置、GitHub、升级 | [docs/operator-guide.md](docs/operator-guide.md) |
| 看每个版本改了什么 | [CHANGELOG.md](CHANGELOG.md) |
| 给项目定制步骤 | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| 了解沙箱拦得住什么、拦不住什么 | [SECURITY.md](SECURITY.md) |
| 看 Kernel 遵守的各项决定 | [docs/adr/README.md](docs/adr/README.md) |
| 修改 SIA 的代码，不管你是人还是 agent | [docs/developer-guide.md](docs/developer-guide.md) 和 [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## 致谢与许可证

SIA 沿用了 Lauren Tan（poteto）的思路，尤其是她的 pstack 技能：规则先落到结构和检查里，然后才写成文字。Kernel 会给每个 Claude Code agent 加载固定版本的 pstack，以及 Matt Pocock 的 mattpocock-skills。两者的 MIT 许可证都保留在 `kernel/vendor/` 里。本项目与两位作者没有隶属关系，也没有得到他们的背书。

SIA 使用 MIT 许可证，见 [LICENSE](LICENSE)。第三方代码列在 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
