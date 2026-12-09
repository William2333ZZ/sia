# 第一版接入的两种智能体是 Claude Code 和 dsh

ADR-0001 要求第一版接入至少两种智能体；我们选 Claude Code 和 dsh（DeepSeek Harness），Codex 留作之后接入的第三种，用来验证"新增一种智能体不用改核心"。

依据（2026-12-09 在开发机上查证）：Claude Code 2.1.337 与 dsh 0.2.2-rc.5 均已安装，且都有"给一个任务、输出结果、退出"的无界面运行方式；Codex 未安装，接入它要先装并登录 OpenAI 账号。两者背后是不同厂商的模型，足以检验异构抽象。

## 实测（2026-12-09）

两者分别在空目录里、无人值守地完成同一个任务：写 `fizz.py` 和 `test_fizz.py`，运行测试，只回复 PASS/FAIL。

- dsh：`dsh --profile headless --permission-mode workspace-write --approval-policy never "<任务>"`，退出码 0，回复 PASS，约 4 秒；思考过程输出到 stderr，最终答复输出到 stdout，另有 `--json` 输出机器可读的事件流，`--session-id` 可续接。
- Claude Code：`claude -p "<任务>" --permission-mode acceptEdits --allowedTools "Bash(python3:*)" Write Edit Read`，退出码 0，回复 PASS，约 10 秒。
- 两者生成的测试都由记录者另行运行复核通过。

结论：原假设"dsh 能在指定目录里无人值守读写文件、运行命令并交回结果"成立。

仍未验证：多步骤的长任务、失败与超时时的表现、多次运行的稳定性。这些风险留到 to-spec 时作为验收条件，不再阻塞本决定。若后续证明 dsh 不可用，第二种智能体改为 Codex（需先安装并登录 OpenAI 账号）。

本决定由智能体自行做出（用户明确表示技术问题不由其决定）。
