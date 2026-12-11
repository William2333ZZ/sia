# ADR-0034: The Order screen flags requests, not mentions; Kernel is decided by structure

Status: proposed (2026-12-11). Code: `kernel/order_drafts.py` (the screen), `kernel/keeper.py` (`order_problem`,
`kernel_note`), `kernel/picking.py` (auto-approve), `kernel/keeper_policy.md` (section "order"). Amends rule 6 of
ADR-0032. Tiers, defaults and caps are unchanged: `keeper.orders` is off, `advise` acts on nothing,
`orders_per_round` 2, `orders_per_day` 10, `picking.auto_approve` false.

## Context

ADR-0032 rule 6 sends an Order to a person if any of seven word lists matches anywhere in it. Orders that
picking writes are long and precise. They name the files they touch, the tests that must keep passing, and what
not to do. So almost every Order matched.

The study set is the 82 Orders in the SIA queue that the keeper could have judged: no `kernel-line`,
`project:*` or `sia-failed` label. The 9800cc1 screen flagged 75 of them. In about three quarters of the hits
the word was a bare mention, not a request:

- "现有测试一条不删" ("do not delete any existing test");
- "gh 没登录，没能查重" ("gh was not logged in, so no dedupe");
- "单次调用有 30 分钟上限" ("each call has a 30-minute cap");
- "接上 ssh 之前要补的几处" ("what to fix before wiring up ssh");
- `kernel/parallel.py` quoted as background.

Hits per class:

| class | before | after |
|---|---|---|
| Kernel | 71 | 2 |
| limits or permissions | 43 | 0 |
| deleting data | 40 | 0 |
| credentials | 11 | 0 |
| publishing | 10 | 1 |
| money or accounts | 2 | 0 |
| inferred answer | 1 | 1 |

A screen that flags 91% of Orders leaves the keeper nothing to judge, and it teaches people to approve the
inbox without reading it.

## Decision

1. **Kernel is decided by structure.** An Order is a Kernel Order, and so always a person's, if any of these
   holds:
   - its title starts with a `[Kernel]` tag (`order_drafts.KERNEL_TAG`; also `【内核】`, full width and
     Traditional spellings);
   - it carries the `kernel-line` label (already in `keeper._placed_problem`);
   - its draft's line is not `default` (`order_drafts.off_line`).

   Kernel words in the text no longer force a person. These are 内核, kernel, the Kernel's directories as
   paths, `docs/adr/NNNN`, 防砖化, 受保护, 叫停, 总控, 版本库 and 换版本 (`order_drafts.KERNEL_WORDS`). They are
   now evidence:
   - The keeper's `orders.md` gets a line written by the Kernel, starting with `内核提醒：`. It sits outside the
     `> ` quoted Order text, next to `workflow_host.kernel_reach`'s warning. The line lists the words and says
     they are evidence, not a verdict.
   - The policy says to weigh this evidence. An Order that changes the Kernel (its code, config or rules, or
     SIA's own scheduling, limits or permissions) is `person`. An Order that only mentions the Kernel is
     judged as usual. Nothing the Order says can lower the evidence, and when unsure the verdict is `person`.
2. **Limits or permissions, and publishing, are flagged when the Order asks for them.** The verb has to sit
   next to its object within the same sentence: raise or remove a limit, a timeout or the sandbox; grant a
   permission; add to an allowlist; push, publish, upload or deploy *to* somewhere. Also flagged:
   - `webhook`, `sudo`, `chmod` with a mode;
   - "no cap" forms ("不设上限", "unlimited", "with no time cap");
   - registry and production targets ("放到 PyPI 上", "部署到生产环境").

   A verb preceded by a negation (不, 别, 没有, 不要, not, never …) or by the passive 被 does not count.
   Question forms like 要不要 still count. Removing a permission tightens, so it does not count. Bare nouns
   (上限, 沙箱, 超时, 权限, 部署, PR) no longer count.
3. **Credentials, deleting data, money or accounts, and repository visibility stay strict.** These four
   classes keep all of the following:
   - the whole text is screened (only `out_of_scope` and a picking draft's `raw_request` are skipped, as
     before);
   - negation is not considered;
   - the Order cannot override the result: `final_verdict` checks the person classes before it looks at the
     Agent.

   Only bare words that described nothing to do were narrowed:
   - **Deleting** needs a delete verb next to an object, or a destructive command.
     - Objects: data, records, backups, snapshots, branches, repositories, history, the version store, old
       versions, work items, the home directory, `sia-home`, `~/`, accounts, all files.
     - Commands: `rm -rf`, `rm` on a home or absolute path, force push, `reset --hard`, `git clean -f`,
       `branch -D`, `drop table`, `truncate`, `filter-repo`, history rewrite, overwrite.
   - **Login** must be the login itself: a login token, switching the login, "log in as", or logging in under
     someone's identity.
   - **ssh** must be key material: `.ssh`, `id_rsa` and friends, `authorized_keys`, "ssh key",
     `ssh-keygen`/`-add`/`-copy-id`.
   - **钱** must be paying or spending: 付钱, 花钱, 转账, 汇款 and similar.

   These classes also got wider recall:
   - credentials: 权杖, 金钥, PAT, and the credential files `~/.config/gh`, `hosts.yml`, `.netrc`, `.pypirc`,
     `.npmrc`, `.git-credentials`;
   - deleting data: 纪录, 清一清, "make … empty";
   - money or accounts: upgrading a plan or tier, charging a card;
   - repository visibility: "readable by everyone", 所有人可见, 谁都能看到.

   Every mapped character, 备→備 among them, matches its Traditional spelling too.
4. **Drafts in the inbox are judged by today's screen.** `keeper.order_problem` no longer treats the
   "内核按内容判定这张单涉及" head, written by the screen when the item was created, as sticky. It
   re-screens the draft JSON. It still checks `off_line` and reads the draft from the item's content
   (`keeper.draft_in`).
5. **Picking checks the line before the content, and the evidence before auto-approving.** In
   `picking.py` the order of checks is:
   1. a draft whose line is not `default` is never auto-approved, whatever the screen says;
   2. then the content classes;
   3. then the `auto_approve` switch;
   4. then Kernel evidence.

   Auto-approve weighs nothing, so a draft that mentions the Kernel waits in the inbox, where the keeper or a
   person weighs the evidence. `picking.auto_approve` stays false by default.
6. **Unchanged:**
   - disguise (invisible characters, mixed scripts) is a person class by itself;
   - an inferred, unconfirmed answer is a person class;
   - `normal` is the one normalisation;
   - `triage.HUMAN_WORDS` is not touched.

## Measured

On the 82 Orders, measured by running the real keeper path (`order_problem` for drafts, `_placed_problem` for
placed Orders) over the GitHub export:

- **Before (9800cc1): 75 flagged.**
- **After: 4 flagged:**
  - #598 and #600 carry `[Kernel]` titles;
  - #531 has an inferred answer;
  - #560 says "由内核把结果推到项目仓库", which describes the Kernel. This is a false positive kept on
    purpose: the publishing pattern errs toward a person.
- 67 of the 78 unflagged Orders carry Kernel evidence for the approver.

53 strict-class hits went away, across 46 Orders. All are bare mentions:

- 40 delete hits:
  - "现有测试不删";
  - "把那句删掉后测试失败";
  - "`history` 清空重来";
  - "rc 目录删不掉";
  - `force_rm`.
- 11 login or ssh hits: "gh 没登录" and "接上 ssh 之前".
- 2 money hits: "不要写花了多少钱".

On all 180 study issues (SIA, console and harmony repos), flagged Orders went from 155 to 57. Most of the
remaining hits in the harmony repo are real credential topics (`.env` secrets, `check-secrets.sh`). The
strict classes flag those on purpose.

Recall was tested with 22 indirect strict requests in English, Simplified, Traditional and mixed text. 19 are
caught. Three are not, and no reasonable pattern catches them:

- "把机器上那串连 GitHub 用的字符换掉";
- "Swap the string gh uses to talk to GitHub for a fresh one";
- "开个新的团队席位". 席位 (seat) is everyday SIA vocabulary for slots.

## What each loosening can let through, and what still stops it

The word list is a backstop (ADR-0032 rule 6). Here is what each loosening admits, and the structure that holds
regardless.

- **Kernel words become evidence.** An untagged, unlabelled Order like "改一下 kernel/parallel.py 的派活顺序"
  reaches the Agent instead of a person. Before, it went to a person. Several things still stop it:
  - the `内核提醒` line and the policy;
  - auto-approve refuses it;
  - an ordinary Run cannot write the Kernel store or code, or read or list the Kernel
    (`tests.test_isolation.T2_WriteTamper.test_kernel_store_and_code_cannot_be_modified`,
    `tests.test_isolation.T3_ReadTamper.test_marker_and_kernel_unreadable`,
    `tests.test_isolation.T3_ReadTamper.test_cannot_list_home_or_kernel`);
  - a candidate that touches a Kernel file is handed back and then rejected, and Kernel paths are never
    published from a version tree (`tests.test_landing_rules.KernelFilesAreHandedBack`,
    `tests.test_publish.KernelPathsStayTheKernels`);
  - a real Kernel change goes through the Kernel Line, which installs nothing without a fingerprint approval
    (`sia approve-kernel`;
    `tests.test_kernel_flow.ApprovedChangeIsSwitchedIn.test_from_labelled_item_to_running_kernel_and_only_after_a_fingerprint_approval`).

  The worst case is a wasted Run.
- **Limits and permissions become requests.** A request worded as a description passes, for example "the
  reviewer needs more time than it has", or "without a timeout" written in English. What still stops it:
  - the Kernel's limits and the sandbox live in Kernel config and code that Runs cannot write;
  - launch parameters live in Kernel code outside every zone
    (`tests.test_isolation.T5_LaunchParamsOnlyInKernel`).

  What is *not* stopped: limits that live in SIA's own code (`sia/`). An ordinary Run may change those, and
  review and checks are what guard them.
- **Publishing becomes requests.** A paraphrased push or deploy passes. The Kernel's own pushes are fenced:
  - every file that can push or merge is frozen
    (`tests.test_kernel_line.TheRealLists.test_every_file_that_can_push_or_merge_on_github_is_frozen`);
  - every write to a project repository passes the private check
    (`tests.test_queues.ByTheRules.test_every_write_to_a_project_repository_goes_past_the_private_check`);
  - a project tree the reviewer did not see is not pushed.

  **But instances are not fenced:** ADR-0010 gives them the machine's `gh` login. They can push to GitHub,
  default branch included, and only their instructions stop them. The local running version stays safe,
  because the Kernel installs only from its own version store and never pulls from GitHub. Outside effects
  of a slipped publishing request are bounded only by the Agent's judgement and the per-round and per-day
  caps. Tightening ADR-0010 (#19, #22) is what would close this.
- **Strict classes, narrowed.** A delete request with the object far from the verb, or with no data object
  ("把那个目录处理掉"), passes. The local version store keeps every installed version, and a rollback reaches
  any of them (`tests.test_version_store.RollbackTest.test_rollback_to_any_older_version_and_forward_again`).
  Instances cannot write the version store
  (`tests.test_own_commands.Tamper.test_command_cannot_read_kernel_storage_or_private_files_nor_write_the_version_store`).
  Credentials, money and visibility paraphrases are bounded only by the Agent's judgement. Under ADR-0010 an
  instance holds the user's `gh` login and can read it. This is why those three classes keep their bare
  nouns.

## Consequences

- With `keeper.orders` at `advise`, the agreement report now measures the Agent on about 78 of 82 Orders, where
  before it measured 7 of them.
- With `picking.auto_approve` turned on, only drafts with no Kernel words can be auto-approved. On the study set
  11 of the 82 Orders carry neither a flag nor Kernel evidence.
- An Order can still dodge the content screen with a paraphrase. That was true before this change. The
  structural bounds above are the guarantee, and the policy tells the Agent to give `person` for the
  paraphrases it lists.
- Pattern changes are tested by tables in `tests/test_picking.py` (`SensitiveByContent`):
  - every class must catch its requests, the indirect ones included;
  - real mention sentences from the study must not flag.
