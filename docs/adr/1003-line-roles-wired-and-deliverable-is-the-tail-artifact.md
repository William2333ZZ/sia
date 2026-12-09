# 非默认 Line 的角色来自同名角色文件，Deliverable 是尾节点的产物

状态：采用（#199，接在 [ADR-1002](1002-station-requirements-two-layers.md) 之后）

## 背景

product-delivery 的角色文件早已写全，却没接进运行：节点没写 `brief` 时智能体只拿到角色名，入口还因此拒绝运行它。
另外，Line 做完时产物只留在历史里，没有约定哪一份是交给 Requester 的 Deliverable。

## 决定

- `definition.load` 把同名角色文件（`foo.json` 配 `foo.roles.json`）读进 `Definition.roles`；节点没写 `brief` 时，
  说明取该角色的提示词加数据规则，再接 Station 通用要求、Line 加的要求（ADR-1002）和上游产物。节点写了 `brief` 就用 `brief`。
  角色文件不合格或缺角色，`check_roles_wired` 在入口报错，不静默只给角色名。默认 Line 没有这条路径，说明不变。
- Deliverable = 尾节点（没有别的节点依赖它的智能体节点）声明的产物，一份 Markdown；正常做完时附在结束摘要后。
  中间产物不算。程序不检查正文格式，要求写在 Station 的 criteria 里。
- 评审站连续 `MAX_IDLE_TURNS` 轮没有给判定，按不通过收尾；评审自己报 `give_up` 按放弃收尾。
- 不在 SIA 一侧解决的事（Order 指定 Line、非候选版本的检查和交付、Capacity 等）记在
  [docs/research/second-line.md](../research/second-line.md)，由内核变更申请承接。
