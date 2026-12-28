# Glossary

SIA is a software factory: an Order comes in, goes through the Stations of a Line, and comes out finished. SIA also changes itself the same way.

## Words of the product

**Order**: A written request from a Requester. It says what is wanted and what counts as done.

**Line**: A chain of Stations joined by a Workflow. A Line takes an Order and produces a Deliverable.

**Station**: One reusable step in a Line, with a purpose, pass criteria, an environment, inputs and outputs. Review never works at what it made itself.

**Workflow**: The order of Stations in a Line and where a failed review sends work back. It also sets the most times work may go back.

**Run**: One pass of one Order through a Line. Each Run starts from a fresh copy of the running version.

**Deliverable**: What a Line hands back when the Run ends. For a software project it is the deployed change, or the finished document.

**Kernel**: The protected base that all Lines share. It gives each Station an isolated environment, keeps records and limits, alone swaps in a new version, and no Line may change it.

**Agency**: One body of work with its own queue. SIA itself is one; a registered project is another.

**seat**: Room for one Run at a time. A seat belongs to an Agency and runs the programs for Implement and Review.

**Capacity**: The quota of one plan that a seat draws on. A seat uses the Capacity of one provider.

**Requester**: The person who places an Order and receives the Deliverable. No technical knowledge is needed.

**Line designer**: The person who chooses Stations, orders them with a Workflow and sets the program at each Station.

**decision maker**: The person or role outside SIA that sets what SIA works on, answers trade-offs, approves exceptions and takes the change note.

**Program**: The power supply of a Station: Cursor or Claude Code does the work at Implement and at Review. It has no name, no rank and no character.

Implementer and reviewer are the names in the settings, for the program at Implement and the one at Review.

## Words of SIA's page

**issue**: An Order.

**project**: An Agency.

**suggestion**: An Order that waits for a yes.

**up next**: An Order that has its yes and has not started yet.

**SIA itself**: The Agency that changes SIA.

When SIA writes a sentence for somebody who reads the page, it says "issue".

## Words of SIA's own change

**version**: A complete state of SIA's own part. A new version replaces the running version only after it passes every check outside it; an old version stays available to go back to.

**candidate**: A version a Run has made and that waits for its checks. A candidate that fails is not swapped in, and the running version stays as it was.

**the check before the swap**: The fixed check the Kernel runs on a candidate before it swaps it in. The candidate must still be able to change itself, by doing one small standard self-change task.

**change note**: The plain-words note that goes with a new version: what changed, why, and the evidence. The Kernel hands it to the decision maker.

**review copy**: The clean copy the Kernel gives Review: only the baseline and the candidate, with no plan, notes, commit messages or attempt number from Implement.

**follow-up**: A problem Review found outside the Order's acceptance criteria, filed as a new Order or issue. It does not block the current Run.

**triage**: The rule-bound decision on a follow-up or on a question from a Run: approve, close, hold, merge or hand to the decision maker. The rules are in `docs/agents/decision-policy.md`.

## Chinese words still in use

| Chinese word | English word of today |
|---|---|
| 智能体 | Program |
| 需求方 | Requester |
| 成品 | Deliverable |
| 验收 | acceptance |
| 自举 | bootstrap |
| 种子 | seed |
| 版本 | version |
| 运行版本 | running version |
| 候选版本 | candidate |
| 防砖化检查 | the check before the swap |
| 决定方 | decision maker |
| 动手方 | implementer |
| 把关方 | reviewer |
| 内核变更申请 | Kernel change request |
| 受保护的内核 | Kernel |
| 考题 | benchmark question |
| 变更说明 | change note |
| 资源上限 | limit |
| 领域 | domain |
| 编排方案 | orchestration |
| 审查副本 | review copy |
| 提问通道 | question channel |
| 席位 | seat |
| 产线 | Line |
| 对象说明 | target description |
| 需求 | Order |
| 尝试 | Run |
