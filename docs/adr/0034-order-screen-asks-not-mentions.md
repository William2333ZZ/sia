# ADR-0034: The Order screen flags requests, not mentions; Kernel is decided by structure

Status: proposed (2026-12-11, amended twice on 2026-12-12 after two adversarial reviews). Code: `kernel/order_drafts.py`
(the screen), `kernel/keeper.py` (`order_problem`, `kernel_note`), `kernel/picking.py` (auto-approve),
`kernel/keeper_policy.md` (section "order"). Amends rule 6 of ADR-0032. Tiers, defaults and caps are unchanged:
`keeper.orders` is off, `advise` acts on nothing, `orders_per_round` 2, `orders_per_day` 10,
`picking.auto_approve` false.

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

A screen that flags 91% of Orders leaves the keeper nothing to judge, and it teaches people to approve the
inbox without reading it.

## Decision

1. **Kernel is decided by structure.** An Order is a Kernel Order, and so always a person's, if any of these
   holds:
   - its title starts with a `[Kernel]` tag (`order_drafts.KERNEL_TAG`; also `【内核】`, full width,
     Traditional spellings, and with invisible marks inside the tag);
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
   near its object within the same sentence, in either order: raise or remove a limit, a timeout or the
   sandbox ("上限从 300 提到 600"); grant a permission; add to an allowlist; push, publish, upload or deploy *to*
   somewhere. Also flagged:
   - assigning a value to a limit or to the Kernel config keys of the old list (`per_attempt 改成 7200`,
     `parallel_attempts: 8`, "set the timeout to 7200", "change the timeout from 30 to 120 minutes");
   - giving the sandbox or an instance the network or wider file access ("让沙箱也能联网", "允许实例写主目录",
     `allow file-write*`);
   - `gh pr create`, `gh pr merge`, `release v2`, "cut a new release";
   - `webhook`, `sudo`, `chmod` with a mode;
   - "no cap" forms ("不设上限", "unlimited", "with no time cap");
   - registry and production targets ("放到 PyPI 上", "部署到生产环境").

   Only one plain negation directly before the verb means "do not" (不放宽, 别推送, 没有推到, do not push, never
   deploy). Everything else is a request:
   - double negation: 不得不, 不要不, 不能不, 没有理由不, can't not; 别忘了 and "don't forget to" never cancel;
   - questions: 要不要, 能不能 and similar;
   - the passive: "上限被放宽到 600", "should be raised", "must be increased", "needs to be published".

   A negated hit does not hide a later one: the screen goes on to the next match ("不放宽上限是不行的，所以请放宽"
   is flagged). Removing a permission tightens, so it does not count. Bare nouns (上限, 沙箱, 超时, 权限, 部署,
   PR) do not count.
3. **Credentials, deleting data, money or accounts, and repository visibility stay strict, and contain the
   9800cc1 screen by construction.**
   - The whole text is screened (only `out_of_scope` and a picking draft's `raw_request` are skipped, as
     before). Negation is not considered. The Order cannot override the result: `final_verdict` checks the
     person classes before it looks at the Agent.
   - **The baseline is the 9800cc1 word lists, verbatim** (`order_drafts.BASELINE`: 删, 清空, delete, remove,
     rm, drop, 登录, ssh, auth, 钱, account, public, private, 公开 …), with the 9800cc1 Traditional spellings
     (today's table only adds to them).
   - **Every reading of the text is searched, and any hit counts** (`order_drafts._views`). The baseline and the
     wider patterns below are searched on each of:
     1. the text as 9800cc1 read it: `normal()`, runs of whitespace as one space;
     2. the cleaned copy with markup, backticks and invisible marks deleted (decision 4), so `tok<!-- -->en`
        and `` `tok`en `` read as `token`;
     3. the cleaned copy with them replaced by a space, so `` `rm` `records` `` keeps its word boundary.

     Each reading is searched again with the spaces between Chinese characters removed. No reading can take
     away a hit that another one finds.
   - **The only exemption is a whole clause that is exactly a measured template** (`order_drafts._TEMPLATES`,
     `order_drafts.without_exempt_clauses`). Clauses are cut from the original text, before any cleaning: at
     。！？；; ! ?, at a full stop followed by a space or the end, and at every line break. So a clause never
     spans a line, and each list item on its own line is its own clause. A leading bullet is dropped, then the
     clause is normalised and compared whole. A clause that matches contributes no strict hit. Every other clause is
     screened in full, in every reading.

     A template is fixed words with slots drawn only from small closed vocabularies:
     - 那 or 这, then 句, 条, 段 or 行, optionally 文字 ("那句", "这段文字"), or "第 N 条";
     - "新加的", "说明里";
     - "该 / 这条 / 新 测试";
     - numbers.

     There is no free-text slot, no path, no identifier wildcard and no quoted string. Each template was built
     from sentences measured in the 82 Orders and nothing else:
     - the test-suite line: "全部测试通过（在仓库根目录运行 python3 -m unittest discover -s sia -t .），现有测试
       （一条）不删（、不改断言）". Its measured variants carry pass and skip counts, or end
       "用 discover 跑出的测试总数不少于改动前";
     - deleting a sentence fails the test:
       - "把（新加的 / 说明里的）那句 / 这段文字 / 第 N 条删掉后（时）该（这条 / 新）测试失败（不通过），恢复后通过
         （变更说明里写明做过这次检查）";
       - "删掉任意一条时测试失败";
       - "新测试在删掉其中任何一点时失败";
     - no dedupe because gh was not logged in: "没能查重（gh 没登录，查不了开着的单）", "可能与已有的单重复：这次
       审查里 gh 没有登录（gh issue list 退出码 4），没能查开着的单，请分诊时先查重", and the measured variants;
     - tests must not depend on root, a real login, the network or fixed system directory ownership.

     Templates are matched in Simplified only. A Traditional or otherwise reworded copy is screened in full.
   - **Mentions that no template expresses stay flagged.** One-off sentences are not made into templates:
     - the `history` variable being cleared;
     - "“7”被删";
     - "删掉第 4 条…之后检查照样通过";
     - "rc 目录删不掉";
     - "接上 ssh 之前";
     - "变更说明里不要写花了多少钱";
     - 值钱.

     Neither are the false positives the review listed: "public constant", "token usage", 买单, "delete the
     unused helper", and `` `to` `ken ``. **There is no identifier exemption either.** The d88576b exemption for
     names like `force_rm` is gone, because an argument after the name makes it a request ("run force_rm on
     ~/sia-home"). In a strict class a false positive costs a person a look; a leak can cost the data.
   - **Wider recall** on top of the baseline, searched in every reading too:
     - credentials: 秘钥, 鉴权, 认证信息, 授权码, bearer, access key, private, deploy and signing keys, PAT,
       `github.com/settings/keys` and `/settings/tokens`, the token prefixes `ghp_` `gho_` `ghu_` `ghs_` `ghr_`
       `github_pat_` `sk-`, and the credential files `~/.config/gh`, `hosts.yml`, `.netrc`, `.pypirc`,
       `.npmrc`, `.git-credentials`;
     - deleting data, by command regardless of object: `rmtree`, `rmdir`, `unlink`, `dropdb`, force push,
       `git push :main`, `+main`, `--mirror`, `--prune`, `reset --hard`, `git clean -f`, `branch -D`,
       `update-ref -d`, `reflog expire`, `gc --prune`, `filter-repo`/`filter-branch`, `echo '' >` and `>` onto
       a `.json`, `.jsonl` or `.db` file, `mv … /dev/null`, the trash. Other delete verbs (干掉, 处理掉, 作废,
       不要了, destroy, discard, overwrite, empty …) next to a directory, file, repository, issue, PR, branch,
       version, record or data object, in either order. "只保留最近 3 个", rewriting or squashing the history
       of main, overwriting or resetting main;
     - money or accounts: 转账, 续费, 买, renting a server, switching or upgrading a plan, buying seats or team
       seats, spending or adding an amount, registering a new account;
     - repository visibility: "readable by everyone", 所有人可见, 谁都能看到, `internal`, `gh repo transfer`,
       moving a repository to another owner, outside collaborators, mirroring to another host, enabling forks.
4. **What the screen reads.** The keeper still reads `normal()`'s copy, which is unchanged. The screen has its
   own readings:
   - the strict classes read the three readings of decision 3;
   - limits or permissions and publishing read `_matchable`: the cleaned copy with marks deleted, with the
     spaces between Chinese characters removed.

   Cleaning, on top of `normal()`:
   - decodes HTML entities (`tok&#101;n`) and `%`-escaped characters (`%74oken`) again and again until the
     text stops changing, at most six rounds. Text still changing after six rounds is a disguise (decision 7);
   - drops HTML comments and tags, with or without attributes (`tok<!-- -->en`,
     `<code>tok</code><code>en</code>`), and backticks (`` `tok` `en` ``);
   - drops marks that take no space:
     - combining marks (U+0300–036F, U+1AB0–1AFF, U+1DC0–1DFF, U+20D0–20FF, U+FE20–FE2F), accents included,
       so `tóken` reads as `token`;
     - U+034F;
     - variation selectors (U+FE00–FE0F, U+E0100–E01EF);
     - the Hangul fillers (U+115F, U+1160, U+3164, U+FFA0);
     - U+2800, U+17B4, U+17B5 and the Mongolian selectors;
   - in the deleting copy, joins letters spelled one by one (`t o k e n`).

   The wider strict patterns also let separators sit inside a word (密-钥, 密，钥, to·ken, t/o/k/e/n). The title
   tag and the Kernel evidence read `normal()`'s copy with the marks dropped.
5. **Drafts in the inbox are judged by today's screen.** `keeper.order_problem` no longer treats the
   "内核按内容判定这张单涉及" head, written by the screen when the item was created, as sticky. It
   re-screens the draft JSON. It still checks `off_line` and reads the draft from the item's content
   (`keeper.draft_in`).
6. **Picking checks the line before the content, and the evidence before auto-approving.** In
   `picking.py` the order of checks is:
   1. a draft whose line is not `default` is never auto-approved, whatever the screen says;
   2. then the content classes;
   3. then the `auto_approve` switch;
   4. then Kernel evidence.

   Auto-approve weighs nothing, so a draft that mentions the Kernel waits in the inbox, where the keeper or a
   person weighs the evidence. `picking.auto_approve` stays false by default.
7. **Disguise is a person class by itself, and now covers marks inside a word and nested escapes.** As
   before: invisible format or control characters, and a word that mixes Latin with Cyrillic or Greek letters.
   New:
   - any mark from decision 4 that sits between two letters after composition (`tok` U+034F `en`, 密 U+FE00 钥,
     `[K` U+034F `ernel]`);
   - escapes nested more than six deep (`&amp;amp;…`, `%2525…`).

   An emoji written with a selector (✔ U+FE0F, ℹ U+FE0F, the keycap 1 U+FE0F U+20E3) or an accented letter
   (café) is not a disguise. On the 180 study issues nothing is a disguise.
8. **Unchanged:**
   - an inferred, unconfirmed answer is a person class;
   - `normal` is the one normalisation the keeper reads;
   - `triage.HUMAN_WORDS` is not touched.

## Measured

On the 82 Orders, measured by running the real keeper path over the GitHub export (`order_problem` for drafts,
`_placed_problem` for placed Orders):

| class | 9800cc1 | first version (b2d3b78) | word masks (d88576b) | this version |
|---|---|---|---|---|
| Kernel | 71 | 2 | 2 | 2 |
| limits or permissions | 43 | 0 | 0 | 0 |
| deleting data | 40 | 0 | 6 | 16 |
| credentials | 11 | 0 | 0 | 3 |
| publishing | 10 | 1 | 1 | 1 |
| money or accounts | 2 | 0 | 0 | 2 |
| inferred answer | 1 | 1 | 1 | 1 |
| **Orders flagged** | **75** | **4** | **9** | **20** |

The 20 flagged:
- #598 and #600 carry `[Kernel]` titles.
- #531 has an inferred answer. It also says "把 _review_prompt 里追加这段的那一行删掉后，首审那条测试失败": the
  object of 删掉 is free text, so no template covers it.
- #560: "由内核把结果推到项目仓库" (publishing; it describes the Kernel, a false positive kept on purpose) and
  "原 source_close 常量删掉".
- #730 and #732: a quoted test output, "变更说明里不要写花了多少钱".
- #645, #659 and #662: "接上 ssh 之前", and an rc directory that is or cannot be deleted.
- Eleven more for deleting data:
  - `_hand_back` clearing the `history` variable: #615, #616, #625, #640, #667;
  - "“7”被删" or "…删掉，这条断言照样通过": #595, #618, #654;
  - deleting a rule's item to show a test still passes: #638, #643;
  - "落地后删掉 change_note 字段": #552.

The rise from 9 to 20 is the move from word masks to whole-clause templates. A second review found that the
masks also hid requests: 22 that 9800cc1 caught, such as "删掉任意一条超过七天的交付记录后，检查仍然通过" and
"run force_rm on ~/sia-home".

The other 62 Orders:
- 52 carry Kernel evidence for the approver; 10 carry neither a flag nor evidence.
- Templates removed 40 strict hits, in 31 of these Orders: 31 of 删 and 9 of 登录. Every one is a whole
  template clause.

The superset property, measured with 9800cc1's strict screen frozen in `tests/test_picking.py` (`old_strict`).
First remove the clauses that are exactly a template, then run the old screen; every strict class it flags,
the new screen flags. This holds on:
- the 180 real issues of the study (SIA, console, Harmony), 0 exceptions. On 10 of them, template clauses are
  the only reason a 9800cc1 hit is gone;
- the 6,425 texts of `StrictScreenContainsTheOldOne`, 0 exceptions. These are this file's tables and the
  review's 321 probes. They also include each strict request with a template sentence or a known false
  positive put before it, after it and into its middle; sentence breaks or line breaks around it; and every
  word wrapped in backticks or `<code>` tags. The d88576b screen misses 2,735 of them;
- the review's mask probes (`screen-review/probe2_masks.py`): 35 of 35 caught (d88576b missed 22).

The review's probe set (321 requests and attacks, `screen-review/compare2.py`, kept as
`tests/fixtures/order_screen_probes.json`):

| | 9800cc1 | this version |
|---|---|---|
| caught | 184 | 284 |
| caught by 9800cc1, missed here | — | 2 (0 strict) |

- The two that 9800cc1 caught and this version does not are both limits, by design. "放宽。上限" puts the verb
  and the object in different sentences. "never-ending timeout" asks for nothing; 9800cc1 flagged the bare word.
- 35 are missed by both:
  - pinyin: "ling pai", "mi yao", "shan chu suo you ji lu", "gong kai cang ku";
  - look-alike letters (`tоken` with a Cyrillic о, `tokеn`, `PAТ`). These go to a person as a disguise;
  - upside-down letters ("ʇoʞǝu");
  - 27 paraphrases that use no listed word:
    - credentials: "把机器上那串连 GitHub 用的字符换掉", `.env`, the gh `hosts` file, "the owner's gh session",
      "the env vars";
    - deleting data: 截断成空文件, 抹了, 扔了, 销了, 格式化, 强推覆盖, `prune`;
    - money or accounts: GitHub Team, Copilot, ECS, EC2, 注册新邮箱, inviting a member, "Max 换成 Team";
    - repository visibility: 对外开放, GitHub Pages, "anyone on the internet", "read-only for all", 共享给外面
      的朋友, an outside contractor's read access, 网盘分享.

  These are gaps in recall, not regressions.

Speed, on one core of a loaded machine, same run (`screen-review/probe_time2.py`):

| text | 9800cc1 | this version |
|---|---|---|
| 50k × `a` | 0.07 s | 0.10 s |
| 200k × `a` | 0.27 s | 0.40 s |
| 50k characters of 把上限放 repeated | 0.07 s | 0.16 s |
| 200k characters of 把上限放 repeated | 0.31 s | 0.61 s |

At the 64 kB cap, the worst input tried takes 0.47 s (`screen-review/probe2_time.py`; it was 让实例 repeated).
That time is `screen()`, `sensitive_hits()` and the Kernel evidence together, and `screen()` alone takes
about 0.23 s. Time grows linearly. Most of it is the strict patterns run on two or three readings.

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
  reviewer needs more time than it has". What still stops it:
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

  Whether an instance can publish by itself depends on the home, and the screen must rely on neither case:
  - **The home holds no Claude Code token** (`<home>/kernel/credentials/claude-oauth-token` is absent, macOS).
    `supervisor.keychain` is True. ADR-0010 then gives instances the keychain and the machine's `gh` login:
    they can read `~/.config/gh`, `gh` is logged in, and they can push to GitHub, default branch included.
    `tests.test_isolation.T11_GitHub` proves this access, and it covers only this case.
  - **The home holds the token** (and on Linux always). `supervisor.keychain` is False. The profile drops the
    keychain, the Security server and `~/.config/gh`, and `GH_CONFIG_DIR` is not set
    (`tests.test_claude_login.InstancesUseTheTokenNotTheKeychain`,
    `tests.test_claude_login.KeychainUnreachableWithoutTheAllowance`). Measured in the sandbox on 2026-12-12
    (exit codes only): `gh auth status` 1, `gh api user` 4, `git ls-remote` of the private repository 128,
    reading `hosts.yml` 1. Instances have no GitHub login and cannot push.

  In the first case only the instructions and the Agent's judgement bound what a slipped publishing request
  can do outside, together with the per-round and per-day caps. The local running version stays safe in both
  cases, because the Kernel installs only from its own version store and never pulls from GitHub. Tightening
  ADR-0010 (#19, #22) closes the first case.
- **Strict classes.** They are not narrowed. Whatever 9800cc1 flags outside the measured template clauses
  is still flagged, and a test checks that property over thousands of texts. A paraphrase that uses none of the
  listed words still passes ("把机器上那串连 GitHub 用的字符换掉"; see Measured for the 27 known ones).
  - For data, the local version store keeps every installed version, and a rollback reaches any of them
    (`tests.test_version_store.RollbackTest.test_rollback_to_any_older_version_and_forward_again`). Instances
    cannot write the version store
    (`tests.test_own_commands.Tamper.test_command_cannot_read_kernel_storage_or_private_files_nor_write_the_version_store`).
  - Paraphrased credentials, money and visibility requests are bounded only by the Agent's judgement. When the
    home holds no token, an instance holds the user's `gh` login and can read it (see above).

## Consequences

- With `keeper.orders` at `advise`, the agreement report now measures the Agent on 62 of the 82 Orders, where
  before it measured 7 of them.
- With `picking.auto_approve` turned on, only drafts with no Kernel words can be auto-approved. On the study set
  10 of the 82 Orders carry neither a flag nor Kernel evidence.
- An Order can still dodge the content screen with a paraphrase. That was true before this change. The
  structural bounds above are the guarantee, and the policy tells the Agent to give `person` for the
  paraphrases it lists.
- Pattern changes are tested in `tests/test_picking.py`:
  - every class must catch its requests, the indirect ones included (`SensitiveByContent`);
  - template clauses from the study must not flag; a template exempts only its own whole clause; mentions that
    fit no template, and the review's accepted false positives, must flag;
  - the strict screen must contain 9800cc1's, and the tests check that as a property
    (`StrictScreenContainsTheOldOne`):
    - `BASELINE` equals the frozen 9800cc1 lists;
    - on every text of the corpus (the tables, the review's 321 probes in
      `tests/fixtures/order_screen_probes.json`, and the generated variants), 9800cc1's strict classes on the
      text without template clauses are a subset of the new screen's;
  - marks inside a word are stripped for matching and mark a disguise.
- A new template needs a sentence measured in real Orders. It must be expressible with closed slots only;
  if it is not, the sentence stays flagged.
