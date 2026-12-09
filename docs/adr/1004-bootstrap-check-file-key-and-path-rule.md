# bootstrap-check 对 data.files 的键与点名路径的规则

内核（`kernel/own_commands.py` 的 `named_files`，决定方核对过源码）给 `data.files` 的事实：

- 键只有路径本身：用户敲 `--file=docs/x.md` 时键是 `docs/x.md`，不是整个词 `--file=docs/x.md`；用户直接敲一个路径时键也是那个路径。
- 每个键的值是 `{"path": 绝对路径, "text": 内容}`，读不了时是 `{"path": …, "error": 大白话}`。
- `data.cwd` 是用户敲命令时所在的目录。内核不给仓库根。

`bootstrap-check` 的做法：

- **只认路径这一种键**，不认整个词。
- **点名只认仓库根下的写法**：点名的路径必须逐字等于某条检查会读的相对路径（如 `docs/agents/decision-policy.md`）；绝对路径、`./` 开头、`..` 开头、别的目录里的同名文件一律退出码 2，提示里给出认得的写法并写明“请在仓库根目录运行”。不做后缀匹配；另用值里的 `path` 核对它等于 `cwd` 下的那个相对路径，不等就报错。
- 点名 `sia/` 下的文件：退出码 2，“sia/ 下的文件现场里已经有，不用点名”。
- 能点名的路径清单 `NAMEABLE` 从各检查用到的路径（`NEEDS`）推出；测试核对两边一致，以及每条“请加 --file=…”提示里的路径都能点名。
- 验收清单本身同样只认仓库根下的相对路径；用绝对路径或 `..` 写法，或 `path` 与 `cwd` 对不上，报错并要求在仓库根用相对路径，不去推测“仓库根”。

测试：`sia/tests/test_bootstrap_check.py` 的 `RealEntry`。
