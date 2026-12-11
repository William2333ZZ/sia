# 怎样设计一条 Line

给 Line designer 的一页说明。一条 Line 就是“把几个 Station 按顺序排好”：每一站干一件事，做完交给下一站。
你要做的是挑站、排顺序、定谁来审查、不通过退回到哪里，最后检查。

这页里每一个标着 `json` 的例子都是一份完整的定义，可以整段抄进一个 `.json` 文件；测试保证它们都能通过检查。

## 先看有什么

```text
sia lines            # 现有的 Line 和 Station 库里全部的站
sia lines default    # 把某一条 Line 一站一站讲出来
```

## 最快的办法：从起步文件改起

```text
sia lines new my-line     # 生成 my-line.json（两站加内核检查，带说明）
sia lines check my-line.json
```

`new` 把起步文件交给内核，由内核搬到你敲命令的当前目录（已有同名文件不覆盖）。写没写成，以输出末尾内核加的那一行为准：
“（内核）已写到 …”就是成了，“（内核）没有写 …：原因”就是没成；命令自己不会说“已生成”。

`check` 要检查的文件，要在命令行上直接写出它的路径（相对路径按当前目录算，文件要真的存在）：内核把内容读好交给命令，
命令不会自己去读路径。读不了时（不是 UTF-8 文本、太大等）会把内核给的原因说出来；没写出文件就给用法提示。

`check` 会告诉你这份定义能不能用。能用，就像 `sia lines <名字>` 一样把它讲一遍；不能用，每个问题一条：
哪一站、什么问题、怎么改。定义文件可以放在任何地方，不用先放进 `sia/definitions/`，`check` 也不会改任何文件。

## 一、挑 Station

每一站都引用 Station 库里已有的站，用 `"station": "站名"`。`sia lines` 的“Station 库”部分列出每个站干什么、
拿到什么、交出什么。常用的几个：

- `implement`：把需求做成改动（拿到需求，交出成果）。
- `review`：独立审查成果（拿到成果，交出成果和审查结论）。是审查站；做成 Line 包时必须写 `reject_to` 和 `max_reworks`（见第三节）。
- `check`、`install`：由内核做的检查和换上新版本，不写在 `nodes` 里，写在最后的 `after` 里。
- `requirement-clarify`、`solution-design`、`delivery-summary`：定需求、写方案、汇总交付。

站名写错了，`check` 会告诉你库里相近的是哪个。

## 二、排顺序

每一站写 `needs`：它排在谁后面。不写 `needs` 的就是第一站，它只能拿到“需求”。
一站要的东西，必须有上游的某一站交出来。例如 `review` 要“成果”，前面就得有 `implement` 或 `solution-design`；
`solution-design` 要“需求定稿”，前面就得有 `requirement-clarify`。对不上时 `check` 会说“第 N 站需要……，但上游没有哪一站交出它”。

`produces` 写这一站交出的东西的名字（自己起，后面的站按它拿）。

最小的一条 Line：

```json
{
  "name": "最小的 Line",
  "purpose": "把需求做成改动，经审查后由内核检查。",
  "nodes": [
    {"id": "work", "kind": "agent", "station": "implement", "produces": ["work_product"]},
    {"id": "check-work", "kind": "agent", "station": "review", "needs": ["work"], "produces": ["verdict"],
     "reject_to": "work", "max_reworks": 2}
  ],
  "after": ["check"]
}
```

## 三、定审查和退回

审查站（`review` 这类引用审查类 Station 的站）审不过时，要退回到它上游的某一站重做，所以 Line 包里的每个审查站都必须写这两样，缺一不可（Line 包在入口就按这个检查，缺了会被拒，退出码 2；默认 Line 和 `sia/definitions/` 里的定义可以省略 `reject_to`）。注意 `sia lines check` 查不出“审查站没写 reject_to”，`check` 通过不等于 Line 包入口会收，交包前自己对一遍：

- `reject_to`：退回到哪一站（写那一站的 `id`，必须是它上游的站）；
- `max_reworks`：最多退几次（至少 1）。超过就按不通过收尾。

只有审查站能写这两样。审的和做的不能是同一个 Station。

常见的写错（前三条 `check` 会指出来，最后一条只有 Line 包入口才拒）：

```text
写了 reject_to 没写 max_reworks     → “写了退回目标但没写最多退几次”
退回目标不在上游                    → “退回目标……不在它的上游”
在 implement 这类非审查站写 reject_to → “这一站不是审查站”
Line 包里审查站没写 reject_to         → “审查站 X 没写 reject_to：审不过没有地方可退”（入口拒收，退出码 2）
```

### 技能请求的上限

自定义 Line 里，同一节点连续请求技能最多 3 次，第 4 次按不通过收尾。技能执行的那一轮如果结尾又请求下一个技能，也算一次，哪怕每个技能都真的做了事。默认 Line 的动手方没有这个上限。设计技能链时，不要让同一节点连续请求 4 个技能（例如 tdd → diagnosing-bugs → code-review → pr 会被截断）；需要更长的链，就拆给不同的节点。

## 四、给这条 Line 加自己的要求

Station 自带通用的合格标准，任何 Line 用它都成立。只对你这条 Line 成立的要求，写在引用它的那一站的 `criteria` 里：

```json
{
  "name": "方案交付",
  "purpose": "把需求定成方案，经独立审查（不通过退回重写）后汇总交付。",
  "nodes": [
    {"id": "clarify", "kind": "agent", "station": "requirement-clarify", "produces": ["requirement"]},
    {"id": "design", "kind": "agent", "station": "solution-design", "needs": ["clarify"], "produces": ["design"],
     "criteria": ["方案里要写明每个用户场景", "每条要求都能被检查"]},
    {"id": "review", "kind": "agent", "station": "review", "needs": ["design"], "produces": ["verdict"],
     "reject_to": "design", "max_reworks": 2},
    {"id": "deliver", "kind": "agent", "station": "delivery-summary", "needs": ["review"], "produces": ["delivery"]}
  ]
}
```

`sia lines` 会把“Station 的通用要求”和“这条 Line 加的要求”分开显示。只能写在引用了 Station 的站上。

## 五、检查

```text
sia lines check 我的定义.json
```

- 能用：输出“能用”，并把整条 Line 讲一遍。先读一遍，看顺序、谁来干、不通过退回哪里是不是你想要的。
- 不能用：一个问题一条，照“怎么改”改完再检查，直到能用。
- 经 sia 入口运行时读不到同目录的角色文件，也读不到领域登记：这两样不检查，通过和不通过的输出末尾都会如实说明。下一条说的是直接读文件时的行为。
- 经 sia 入口运行时，`check` 不查同目录的角色文件（`我的定义.roles.json`），所以通过与否都不代表角色文件没问题；站没写 `brief`、指望角色文件按角色取提示词的，在这里查不出来。只有不经内核、直接调用 `linedesign.check` 读文件时，才会一起检查角色文件：角色名要对得上，站写了 `role`、角色文件里有这个角色，就不用再写 `brief`（运行时按角色取提示词）；写了 `brief` 则以 `brief` 为准。顶层 `deliverable` 指名产出 Deliverable 的尾节点。

- `check` 认的顶层键、每条规则都以 `sia/definition.py` 为准（`TOP_KEYS`、`collect`），`check` 只把它的结果讲成大白话；SIA 自带的每条 Line 定义都要通过 `check`（有测试逐个跑）。
- 一条 Line 要出现在 `sia lines` 里属于某个领域：在 `sia/domains/<领域>.json` 的 `lines` 里登记“键 → 定义文件名”（定义文件在 `sia/definitions/`）。

## 默认 Line 在给谁干活

默认的软件开发 Line 里“因对象而异”的话（教训文档、检查命令、收尾材料的节名等）不写在 Line 定义或编排代码里，而是在**对象说明**里：
SIA 自改用 `sia/targets/sia.json`，外部项目由编排输入的 `project` 键生成。字段和生成方式见 [docs/target.md](target.md)。

## 改完之后

`check` 通过只说明定义本身没毛病。把它放进 `sia/definitions/`、接成实际使用的 Line，是另外的事，要决定方点头。
