# SIA

[English](README.md) · 简体中文

**SIA 是开在你自己电脑上的一座软件工厂。写好的请求从一头进去，依次经过一条 Line 上的各个工位，从另一头出来的改动已经审查过、测试过。合并之前，SIA 还会亲自运行你的测试。**

SIA 还很年轻。Mac 和 Linux 上都能运行，不用部署任何服务。没有你的批准，什么都不会开始。Linux 支持目前还是[实验性的](#你需要准备什么)。

由谁来干活，你自己选：Cursor 加几乎任何一家模型服务，Google 的 Antigravity [加 Gemini](#用-gemini-干活)，或者 Claude Code 加你的 Claude 订阅。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/today-dark.webp">
  <img src="docs/assets/today-light.webp" width="1040" alt="SIA 网页的首页。开头一句是：SIA 运行正常，2 条在做，1 件事等你。下面是 Default Line 最近一小时：Implement、Review、Check、Deliver 和“已完成”各占一行，横条是经过那里的 Order。同一条时间轴上还有 SIA 写了多少 token、处理器有多忙、其中多少是 SIA 用的，以及内存用了多少。旁边有一个问题在等回答。">
</picture>

<sub>这就是 SIA 的网页，图里的项目和工作都是虚构的。</sub>

**Order** 就是你写下的请求，**Line** 是它依次经过各个工位的那条路。**Kernel** 是 SIA 里负责运行 Line、测试和合并的部分，工位上干活的程序改不了它。

## 先试一下

```bash
(d=$(mktemp -d) && cd "$d" && curl -fsSL https://codeload.github.com/William2333ZZ/sia/tar.gz/master | tar xz && sh sia-*/install.sh)
```

这一行只为你自己安装 SIA，不需要 `sudo`，下载量大约 2 MB。代码放在 `~/.local/share/sia`，`sia` 命令放在 `~/.local/bin`。不是它自己放的东西，它不会覆盖；做了什么，它都会告诉你。装好后打开一个新终端：

```bash
sia demo
```

不用注册账号，不用 Docker，也不用模型，只要有 `git` 和 [Python 3.10 或更新的版本](#你需要准备什么)。演示不到半分钟就能跑完。

演示会在一个新的临时文件夹里建一个小项目，请你批准一条请求。接着你会看到它依次通过每个工位，看到合并后的改动，还有一条能把这些全部删掉的命令。演示里没有调用模型，由脚本给出固定结果。沙箱、测试和合并都是真的。

演示结束时会问你要不要在浏览器里打开上面那个网页。这个网页是 [SIA console](https://github.com/William2333ZZ/sia-console)，第一次打开时从 GitHub 下载，只在这台电脑上运行。

想先读代码再运行，就把它克隆下来：`git clone --depth 1 https://github.com/William2333ZZ/sia.git`。在克隆下来的文件夹里，`sh install.sh` 安装的就是这一份，`bin/sia demo` 则什么都不用装就能跑。

## 它怎么工作

上图的上半部分是一条正在干活的 Line。一行是一个工位，一根横条是一条 Order 在那里待的时间。下半部分是这些工作用掉的 token 和电脑资源，和上面共用一条时间轴。每个工位只做一件事：**Implement** 动手改，**Review** 审查，**Check** 运行你的测试，**Deliver** 合并改动或者开一个 pull request。从头到尾走一遍，叫一次 **Run**。

工位上没有谁有名字或者头衔，你也不用带一群员工。在 Implement 和 Review 干活的是一个编程程序，不另外选就是 Cursor，每次都在沙箱里。Check 和 Deliver 是 Kernel 自己的工位，谁也跳不过。

- 你一批准 Order，SIA 就锁定它的文字，各个工位照着做的就是你读过的那一份。
- 工位遇到要你拿主意的事，会停下来问你。用 `sia inbox` 能看到它问什么、为什么问，这次 Run 会等你回答。
- Review 不放行、测试没通过，或者和更新的代码冲突，Order 都会退回 Implement。Review 最多连续退回两次，Kernel 在一次 Run 里最多退回两次。再不过，这次 Run 就以失败结束，什么也不交付。最后一次审查时如果只剩个别情况没满足，改动照样放行，这些情况另立一条后续 Order。
- 改动经过了 Review 审查、Order 还是失败的，SIA 会自己再做一次。还是不行，就等你决定。
- 如果项目在 GitHub 上，最后一步是开一个 pull request，合不合并由你决定。
- 项目可以有自己的 Line，比如动手之前先写计划。见[给你的项目做一条 Line](docs/build-your-own-line.md)。

## SIA 有什么不同

下面每一条都能在代码里查到。

- **测试说了算。** 交付之前，Kernel 会亲自运行你的测试命令。命令写在 Kernel 的设置里，所以哪一站、哪条 Order 都改不掉它，也跳不过它（[ADR-0025](docs/adr/README.md#adr-0025-runs-for-registered-projects)）。测试用的就是 Review 放行的那些文件。如果这期间你的分支有了新提交，Kernel 会先把它们合进来，对合并后的结果跑测试，通过就交付，不会再审查一遍。不过测试本身是你项目里的文件，Implement 这一站可以改。怎么防，见[沙箱拦不住什么](SECURITY.md#what-it-does-not-stop)。

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/sent-back-dark.webp">
    <img src="docs/assets/sent-back-light.webp" width="460" alt="SIA 网页上一条 Order 走过 Line 的过程。Implement：22 分钟，后来又用了 7 分钟。Review：8 分钟，后来又用了 6 分钟。Check：1 分钟，后来又用了 1 分钟，退回过一次，第二次通过。Deliver：6 秒。">
  </picture>

  <sub>还是那份虚构的工作。第一版改动 Review 放行了，但测试没过，Kernel 把它退了回去。</sub>

- **Review 审查的不是自己做的东西。** 它在另一个沙箱里运行，不能修改这份改动。在默认的 Line 里，它拿到的是做好的改动，看不到 Implement 的计划、笔记和提交说明（[kernel/review_copy.py](kernel/review_copy.py)）。如果是修 bug，它还会拿到 Implement 报告的修复前后的输出，并把那项检查重新跑一遍。
- **干活的 AI 不能推送代码。** 在 `sia start` 建好的环境里，干活的程序手里没有能访问你 GitHub 账号的登录凭证。推送代码的是 Kernel，而且要先通过它自己的检查（[SECURITY.md](SECURITY.md#what-the-sandbox-stops)）。
- **它会改进自己，你随时能退回去。** 提示词和步骤顺序属于 SIA 自己的那部分代码，Run 可以修改它们。这部分每出一个新版本，Kernel 都会先测试，再让它完成一次小改动，证明它还能干活，旧版本也全都留着。`sia rollback <version>` 退回的是 SIA 自己的这部分，不会动你的项目。到 2026 年 12 月 22 日，各次 Run 已经为 SIA 自己合并了 [264 个 pull request](https://github.com/William2333ZZ/sia/pulls?q=is%3Apr+is%3Amerged+base%3Asia-live)，都在 `sia-live` 分支上。你装好的 SIA，起点就是它这样自己改出来的一个版本。
- **它能自己找下一件事做，改进的是它自己。** 队列空了，SIA 可以起草一些改进 SIA 的 Order。一开始，它只针对自己的记录里已经出现的毛病起草修复，你也可以给它定一个目标。它不会替你的项目找活。这个功能默认关闭，打开的办法见[让 SIA 自己找活干](docs/operator-guide.md#let-sia-pick-its-own-work)。打开之后每条 Order 仍然由你批准，除非你把自动批准也打开（[ADR-0024](docs/adr/README.md#adr-0024-sia-picks-its-own-work-when-idle)）。
- **不用部署任何东西。** SIA 只要 Python 和一个文件夹，没有数据库，也没有要装的依赖包（[tests/test_boundaries.py](tests/test_boundaries.py)）。它的网页由这台电脑上的一个小网络服务提供：用命令打开的，命令一停它就停；点一下打开的，一天没人用就自己停。

## 你需要准备什么

| 想做的事 | 需要 |
|---|---|
| 跑演示，并在浏览器里看 | `git`，以及 Python 3.10 或更新的版本。在 Mac 上，Python 要装在个人文件夹之外，比如用 [Homebrew](https://brew.sh) 装，因为 macOS 自带的太旧。不管你的终端启动的是哪个 `python3`，SIA 都会自己找到它。在 Linux 上还要有 bubblewrap。 |
| 用在自己的项目上 | 再加 Cursor 和一个模型服务，下面有说明。项目就是这台电脑上的一个文件夹。它还不是 git 仓库也没关系，SIA 可以帮你变成仓库。最好有一条能测试它的命令：没有测试的话，每个改动只有 Review 会看。请留出 2 GB 的空闲磁盘空间。 |
| 换用 Gemini | Google 的命令行程序 [Antigravity](https://github.com/google-antigravity/antigravity-cli)，再加一个开通了付费的 Gemini API key。步骤见[用 Gemini 干活](#用-gemini-干活)。 |
| 换用 Claude Code | [Claude Code](https://claude.com/claude-code) 加 Claude 订阅，用 `sia start --agent claude-code` 设置。其他程序要多做一些设置：在 Mac 上能用 Codex 或 MiniMax Code，在 Linux 上能用 OpenCode。 |
| 在 GitHub 上收到 pull request | 再加已经登录的 [`gh`](https://cli.github.com)。然后在 SIA 的网页上点 **Connect a Project…** 接上你的仓库，或者用 `sia project onboard <owner>/<repo>`，步骤见 [GitHub 上的项目](docs/operator-guide.md#a-project-on-github)。如果仓库是公开的，SIA 会先问你：它在那里写的内容，是不是谁都可以看。 |
| 在 Linux 上运行 | 和在 Mac 上一样。Linux 支持还是[实验性的](docs/operator-guide.md#linux)。2026 年 12 月 26 日，在一台真实的 Ubuntu 22.04 服务器（x86_64）上，凡是能在那里运行的测试全部通过了。在同一台机器上，还用真正的 Cursor 程序和一个照脚本回答的模型，从 `sia start` 一直做到第一条 Order 合并完成。那次没有试过要花钱的模型服务。SIA 装在服务器上时，`sia open` 会告诉你怎样在自己电脑的浏览器里看它的页面。在 Linux 上用 Claude Code 或 Antigravity 是要你自己打开的实验。 |

**Cursor** 负责干活，用的是 SIA 自带的 pstack 指南。这个程序来自 x.ai，自称 grok。cursor.com 安装的 Cursor 程序是另外一个，SIA 用不了。如果你还没装对的那个，`sia start` 会给出安装它的那一行命令。不需要 Cursor 账号。

**模型服务**运行 AI 模型，让你的程序通过网络使用它们。Cursor 靠其中一个模型思考。只要能接收 OpenAI 的 “chat completions” 格式的请求，哪家都行，很多服务把这叫作“兼容 OpenAI”。它会给你三样东西：一个给程序用的网址，叫 base URL；它有哪些模型，各叫什么名字；还有一个 API key，相当于给程序用的密码。多数服务按 token 收费，一个 token 就是一小段文字。密钥由 Kernel 保管，Cursor 看不到。

## 用在你自己的项目上

把 `~/code/my-app` 换成你项目的文件夹：

```bash
sia start ~/code/my-app
```

`sia start` 一次只问一个问题，动任何东西之前都会先问你。SIA 从一个 git 提交开始干活。如果你的文件夹里还没有提交，它会先说清楚第一个提交里会放什么、哪些留在外面（比如 `.env`），你同意之后才做。然后依次问：

1. SIA 自己的文件夹放在哪里（不另外指定就是 `~/sia-home`），一次 Run 最多用多少分钟。
2. 模型服务的 base URL 和 API key。输入 API key 时屏幕上不会显示。然后 SIA 问这家服务有哪些模型，你从里面选一个。
3. 一次 Run 最多用多少百万 token，一天最多用多少。如果按 token 付费，真正管住账单的是每天的上限。随后 SIA 会让模型回答一个词，得到回答之后才保存这些设置。
4. 用哪条命令测试你的项目。SIA 会把找到的那条给你看，并试跑一次。还没有测试，就直接按回车。

SIA 在自己的副本上干活，只有你开口时才往你的文件夹里写东西。想停就回答 `n`，它会给出一条命令，下次从停下的地方接着来。每一步的说明见[操作手册](docs/operator-guide.md#what-sia-start-does)。

最后，`sia start` 会打印出提交第一条 Order 要用的命令，里面已经填好了你的文件夹和编号，照着复制就行。它们做的事是：

1. `sia order add` 提交你写在 `order.md` 里的 Order：改什么、改哪里、怎样算做完。每一站只照这段文字和项目本身干活。
2. `sia approve` 批准它。在这之前什么都不会运行。之后也可以[改主意](docs/operator-guide.md#change-your-mind)：`sia order drop` 会停下它的活，并关闭这条 Order。
3. `sia serve --until-idle` 开始干活。如果你让 `sia start` 把 SIA 留在后台一直运行，它就不打印这一行，SIA 会自己接这条 Order。`sia status` 告诉你结果，`sia changes` 告诉你改了什么。
4. `sia project bring` 把做好的改动从 SIA 的副本拿到你的文件夹里。

这些命令在哪个终端里都能自己找到 `~/sia-home`。如果你给 SIA 另外指定了文件夹，`sia start` 会先打印一行，告诉终端它在哪里。

想让 SIA 一直干活，就去掉 `--until-idle`：`sia serve` 不会自己退出，你批准一条 Order，它就做一条。`sia service start` 把这件事交给系统。

它打印的最后一条命令要在另一个终端里运行，会在浏览器里打开 SIA 的网页，你可以在那里看着这次 Run 进行，回答它的问题，也可以提出下一件事并让它开始。用你自己的话说出想要什么，点 **Let SIA Write It**，SIA 就把它写成一份完整的 issue，发出之前你还可以改。一次要的东西很多时，它先写第一步。这一步做完后，它的页面上已经备好下一步，看过就能发出。点那里的 **Connect a Project…**，就能把另一个项目交给 SIA，可以是文件夹，也可以是 GitHub 上的仓库。如果你让 `sia start` 把 SIA 放进了应用里，点一下它就能打开这个网页，不用再开终端。在 Mac 上，按 ⌘ 和空格，输入 SIA，再按回车。想收 pull request 的话，见 [GitHub 上的项目](docs/operator-guide.md#a-project-on-github)。

## 用 Gemini 干活

Google 自己的编程程序 Antigravity 可以代替 Cursor，用 Gemini 模型干活。SIA 给它的指南和 Cursor 的一样，是 poteto 的 [pstack](#致谢与许可证)。不需要 Antigravity 账号，只要一个 Gemini 的 key。

1. 安装 Antigravity 的命令行版本，它的命令叫 `agy`。

   ```bash
   curl -fsSL https://antigravity.google/cli/install.sh | bash
   ```

2. 在 [Google AI Studio](https://aistudio.google.com/apikey) 创建一个 Gemini API key，并给它开通付费。之后 SIA 用多少，Google 就向你收多少钱。没有开通付费的 key 不花钱，但 Google 每天只让它发很少的请求，一次很小的 Run 都可能不够用。
3. 让 SIA 用它干活。

   ```bash
   sia start --agent antigravity
   ```

SIA 会问你 key 和用量上限。如果你的电脑要通过 HTTP 代理才能连上 Google，它也会问你代理地址。它从 Google 给这个 key 提供的 Gemini 模型里列出最多三个。直接按回车，它就用第一个有回答的；想用别的，就输入那个模型的名字。Antigravity 看不到你的 key：key 由 SIA 保管，每个请求都由它自己填上。

已经在用的 SIA，也是同一条命令。它先试 Gemini，让 Gemini 接手之前会问你。你的项目、Order 和限制都不变。想换回来，就把命令里的名字换成原来的程序，`cursor` 或 `claude-code`，再运行一次。比本页旧的 SIA 要先[升级](docs/operator-guide.md#upgrade)。

这项功能很新。2026 年 12 月 30 日，在一台 Mac 上，SIA 用真正的 Antigravity 做完了第一条 Order，从批准一直到合并，Google 的模型由脚本代替。还没有哪个 Gemini 模型在 SIA 里干过活。如果你试了，请[告诉我们结果](https://github.com/William2333ZZ/sia/issues/new?template=how-it-went.yml)。在 Linux 上用 Antigravity 是[要你自己打开的](docs/operator-guide.md#linux)实验。操作手册里有[更多关于 Antigravity 的说明](docs/operator-guide.md#antigravity-as-the-worker)。

## 安全限制

- 干活的程序在操作系统的沙箱里运行。除了一小份列明的路径，它读不了你的个人文件夹，也只能往自己的文件夹里写。在 macOS 上它能上网，所以它读得到的东西，也就发得出去。沙箱拦得住什么、拦不住什么，见 [SECURITY.md](SECURITY.md)。
- 每次 Run 到了你设的时间上限就停，每次调用程序最长 30 分钟，每个程序在一次 Run 里最多调用 80 次。用 Cursor 或 Antigravity 时，一次 Run 用的 token 到了你设的上限也会停；一天的 token 用完了，新的活就等到第二天。用 Claude Code 时，你设的是花费上限，单独一次调用可能先超过它，然后才被 Kernel 停下。连续 5 次 Run 失败之后，新的活会一直等到你运行 `sia unpause`。
- 只有你能放宽限制：要么亲手改 `~/sia-home/kernel/config.json`，要么批准一次对 Kernel 的改动。沙箱里碰不到这个文件，Order、Line 包和 SIA 自己的代码里写什么都改不了它。
- SIA 的网页只认 `sia open` 打印出来的链接。每次启动链接都会换新的，SIA 不会让干活的 AI 看到它。如果你让别的 AI 程序操作你自己的浏览器，它也能在那个网页上替你开始工作。
- 在 GitHub 上，SIA 开完 pull request 就停。只有你设置了 [`merge_projects`](docs/operator-guide.md#config)，它才会自己合并。
- 下面这些都默认关闭，要你在那个文件里打开：让 SIA 自己找活干，替你决定小事（keeper 和 triage），以及让 SIA 修改 Kernel 本身。
- `sia stop` 会停下所有 Run，做到一半的活都留着。`sia order hold` 只对一条 Order 这样做；`sia pause` 之后，SIA 做完手上的活，不再开始新的。

## 该用 SIA、LoopForge，还是直接用编程 agent？

**直接用编程 agent**，比如 Cursor 或 Claude Code，适合边聊边摸索、随时纠正方向的活。它还能在编辑器里用，也支持 Linux 和 Windows。SIA 不是来取代它的：干活的还是它，SIA 管的是你不在旁边盯着时该发生的事。在 Claude Code 里，其中一部分你也可以自己搭，用[审查 agent](https://code.claude.com/docs/en/sub-agents)、[hooks](https://code.claude.com/docs/en/hooks) 和[给 shell 命令用的沙箱](https://code.claude.com/docs/en/sandboxing)，这个沙箱要你自己打开。

**[LoopForge](https://github.com/Tencent/LoopForge)** 更适合团队，也更适合这样的需要：自己画工作流，在中间安排人来审批；活做到一半时能插话纠正或者接手；让活按时间表自动开始；在 Linux 上正式使用，而不只是试试。它的功能比 SIA 多得多，在 GitHub 上关注它的人也多得多。

**SIA** 适合一个人用：把请求写下来交出去，拿回来的改动已经过了审查和项目自己的测试，而且什么服务都不用部署。

| | LoopForge | SIA |
|---|---|---|
| 开始使用 | [Docker 和 Python 3][lf-start]。脚本会启动数据库和网络服务，你再注册一个账号 | `git` 和 Python，再加一行安装 SIA 的命令。不用运行服务器，也不用账号 |
| 没有模型时能试什么 | [一条由脚本和审批组成的工作流][lf-demo] | 一条完整的请求，从批准到合并，改动和审查由脚本给出 |
| 能干活的程序 | [十种][lf-agents]，从 Claude Code、Codex 到 Kimi Code 和 Pi | Cursor、Claude Code 或 Antigravity。多做一些设置，在 Mac 上还能用 Codex 或 MiniMax Code，在 Linux 上能用 OpenCode |
| 自己的工作流 | [可视化设计器][lf-designer]，有脚本、审批和四条自带的工作流可以起步 | 自己写 JSON 文件，没有设计器 |
| 另外单独审查 | [四条自带的工作流里都有][lf-review]，自己的工作流里也可以加 | 每次交付改动之前都有 |
| 你的测试 | 三条自带的编程工作流里[由 agent 运行][lf-steps]。你可以加上不靠 agent 的[脚本步骤][lf-script]或[命令检查][lf-check] | 交付之前由 Kernel 运行 |
| 谁来推送代码 | agent。[在聊天里][lf-chat]，[默认][lf-ask]要你同意之后才推。在三条自带的编程工作流里，[要有人验收之后][lf-steps]才推 | Kernel。干活的程序没有 GitHub 登录凭证 |
| 你的审批 | 工作流的[任何一步][lf-gate] | 开工之前，以及 GitHub 上的 pull request |
| 干活途中 | [可以插话纠正、暂停、接手，或者从任意一步重跑][lf-steer] | 可以回答它的问题，停下一个或所有 Run、以后再继续，或者放弃这条 Order。不能中途纠正，也不能从某一步重跑 |
| 按时间表运行 | [定时任务][lf-schedule] | 没有 |
| 沙箱 | [Docker 容器][lf-sandbox]，或者[你自己机器上][lf-native]操作系统的沙箱 | 操作系统自带的沙箱 |
| 使用的人 | [一个团队][lf-team]，有账号、项目和成员 | 一个人，一台电脑 |
| 能连接 | [GitHub、GitLab 等 Git 平台][lf-git]，以及[企业微信、飞书和钉钉里的聊天][lf-chats] | GitHub 的 issue 和 pull request |
| 花费 | [token 和费用报表][lf-cost] | 用 Cursor 和 Antigravity 时限制 token；用 Claude Code 时限制花费，还能看到订阅额度用了多少。没有报表 |
| 自我改进 | 打开之后，根据以往的运行[改写角色的提示词和规则][lf-better]。先拿以往的运行回放验证，再由人确认，先在一部分任务上试，然后发布。可以回退 | 用 Order 修改自己的代码和提示词，要经过审查和 SIA 自己的测试。可以回退 |
| 运行环境 | [Linux 和 macOS][lf-start] | macOS。Linux 还是实验性的 |

<sub>核对于 2026 年 12 月 23 日，对照的是 LoopForge 0.4.6，提交 [`86bcbcd`](https://github.com/Tencent/LoopForge/tree/86bcbcd7cc033f259ff92d69694b8f1561e48445)。每个链接都指向所依据的那一行。两者都免费，都用 MIT 许可证。如果有写错或过时的地方，请[提一个 issue](https://github.com/William2333ZZ/sia/issues)。</sub>

[lf-start]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L73-L93
[lf-demo]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L97-L103
[lf-agents]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L39
[lf-designer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L185
[lf-review]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L10
[lf-steps]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/migrations/seed/001_public_catalog.sql#L7-L9
[lf-script]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L164
[lf-check]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/domain/workflow.go#L10-L20
[lf-chat]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L7
[lf-ask]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/internal/httpapi/assistant_approval.go#L16-L36
[lf-gate]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L165
[lf-steer]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L47
[lf-schedule]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L189
[lf-sandbox]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L69
[lf-native]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/conversation-workspaces.md?plain=1#L56-L59
[lf-team]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L192
[lf-git]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L95
[lf-chats]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/deployment.md?plain=1#L273
[lf-cost]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/README.md?plain=1#L190
[lf-better]: https://github.com/Tencent/LoopForge/blob/86bcbcd7cc033f259ff92d69694b8f1561e48445/docs/rsi-workbench.md?plain=1#L3-L20

## 常见问题

### 要花多少钱？

SIA 免费，要付钱的是模型。用 Cursor 时，你的模型服务按它自己的价格收 token 的钱。token 用得很快：有一次 Run 只做了一个很小的改动，就用了四百多万 token，其中大部分是从服务的缓存里读的，很多服务对这部分收费更低。用 Antigravity 时，Google 按你的 Gemini key 收费。没有开通付费的 key 不花钱，但 Google 每天让它发的请求太少，不够平常干活用，而且 Google 可能会用发过去的内容来改进它的产品。用 Claude Code 时，Run 用的是你的 Claude 订阅，用 `sia status --all` 能看到额度用了多少。

### 一次 Run 要多久？

以分钟计。2026 年 12 月 9 日到 22 日，修改 SIA 自己那部分的 Run 里，一半用了大约 10 分钟或更短，四分之三不超过 15 分钟，从 Run 开始算起，中途的暂停也算在内。这些改动都不大，也写得清楚，大多由 Claude Code 完成，失败的 Run 没有算进来。换一个模型可能会更久。

### 它会弄坏我的项目吗？

SIA 不会自己去改你的文件夹。做好的改动先放在 SIA 的副本里，等你用 `sia project bring` 拿过来，这一步只往你的文件夹里加提交，不会去掉任何东西；或者放在 pull request 里，等你合并。只有你打开了 [`merge_projects`](docs/operator-guide.md#config)，SIA 才会自己合并 pull request。

### 我的代码会发到哪里？

发给你选的模型服务，和你直接用编程 agent 时一样。如果连接了 GitHub，也会发到 GitHub。SIA 没有自己的服务器。在 macOS 上干活的程序能上网，所以被误导的 AI 有可能把你的代码发到别处。

### 什么样的项目能用？

只要有一条测试命令，全部正常时退出码为 0，就能用。这条命令只会拿到 git 里保存的文件，所以不能指望现成的 `node_modules` 文件夹或 Python 虚拟环境。见[关于检查命令](docs/operator-guide.md#set-up-by-hand)。

### 终端要一直开着吗？

不用。运行 `sia service start`，之后 SIA 崩溃了会自己恢复，电脑重启后你一登录它也会回来，直到你运行 `sia stop`。见[让它一直运行](docs/operator-guide.md#keep-it-running)。

### 崩溃或重启会丢掉工作吗？

最多是正在做的那一步，SIA 会重做它。为了验证这一点，在完成的改动合入的每一步，都杀掉过 SIA 的进程，用虚构的工作试了超过 90,000 次。没有丢过改动，也没有哪个改动合入两次。断电时，电脑会丢掉还没写进磁盘的内容，这种情况没有测过。

### 它做到什么程度了？

还很年轻。最新的发布版本是 `v0.4.0`，本页写的是 `master` 上的代码，可能比发布版本新。SIA 说的是英文，只剩一行中文：你让它自己挑活以后，它给自己提的 Order 的第一行。操作手册等其他文档目前只有英文版。

你装过或者升级过 SIA 吗？请[告诉我们过程怎么样](https://github.com/William2333ZZ/sia/issues/new?template=how-it-went.yml)，一切顺利也请说一声。

### 怎么升级，怎么卸载？

把安装的那一行再运行一次，就是升级。干过活的环境会继续用原来的 Kernel，直到你运行 `sia switch-kernel`；想退回去就运行 `sia switch-kernel --back`，见[升级](docs/operator-guide.md#upgrade)。要卸载 SIA，运行 `sh ~/.local/share/sia/install.sh --remove`。它不会动你的 SIA 文件夹，见[卸载 SIA](docs/operator-guide.md#remove-sia)。

## 接下来读什么

| 想做的事 | 去读 |
|---|---|
| 日常使用 SIA：术语、命令、设置、GitHub、升级 | [docs/operator-guide.md](docs/operator-guide.md) |
| 看每个版本改了什么 | [CHANGELOG.md](CHANGELOG.md) |
| 给项目定制步骤 | [docs/build-your-own-line.md](docs/build-your-own-line.md) |
| 了解沙箱拦得住什么、拦不住什么 | [SECURITY.md](SECURITY.md) |
| 看 Kernel 遵守的各项决定 | [docs/adr/README.md](docs/adr/README.md) |
| 修改 SIA 的代码，自己动手或者用编程 agent | [docs/developer-guide.md](docs/developer-guide.md) 和 [CODING_STANDARDS.md](CODING_STANDARDS.md) |

## 致谢与许可证

SIA 沿用了 Lauren Tan（poteto）的思路，尤其是她的 pstack 技能：规则先落到结构和检查里，然后才写成文字。Kernel 会给 Cursor、Claude Code 和 Antigravity 加载它自带的固定版本的 pstack，给 Claude Code 再加上 Matt Pocock 的 mattpocock-skills。两者的 MIT 许可证都保留在 `kernel/vendor/` 里。本项目与两位作者没有隶属关系，也没有得到他们的背书。

SIA 使用 MIT 许可证，见 [LICENSE](LICENSE)。第三方代码列在 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
