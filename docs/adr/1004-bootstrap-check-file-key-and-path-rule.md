# bootstrap-check 对 data.files 的键与点名路径的规则

ADR-0015 没写明 `--选项=路径` 时 `data.files` 的键是整个词还是只有路径。`bootstrap-check` 的做法：

- 两种键都认，先试整个词（`--file=路径`），再试路径。
- 点名的路径按条目里的绝对 `path`（缺了就按 `cwd`）规范成仓库相对路径；`./`、绝对路径、子目录写法都算。
- 没有哪条检查会读的点名，报错（退出码 2）并写明正确写法 `--file=docs/agents/decision-policy.md`。

测试：`sia/tests/test_bootstrap_check.py` 的 `RealEntry`。
