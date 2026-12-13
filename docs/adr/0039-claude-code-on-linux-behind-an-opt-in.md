# ADR-0039: Claude Code on Linux, behind an opt-in

Status: proposed (2026-12-13). **Experimental and unverified: no part of this ran on a real Linux machine.** The
owner declined a VM for now, so everything below is built and unit-tested on macOS with the platform mocked.
It stays behind an explicit opt-in until the test matrix in section "How to prove it" has passed.

Code: `kernel/launcher.py` (`bwrap_base`, `bwrap_version`, `require_sandbox`, `sandbox_fix`, `bwrap_argv`,
`hidden`, `serving_egress`, `checked_linux`, `linux_problem`, `ptrace_problem`, `_linux_env`, `_added`),
`kernel/egress.py` (new), `kernel/agents.py` (`EGRESS_BOOT`, `through_egress`, `ClaudeCodeAdapter`, `claude_argv`),
`kernel/supply.py` (`Program.linux`, `Program.egress`), `kernel/config.py` (`startable`), `kernel/sandbox_run.py`,
`kernel/calls.py`, `kernel/login_check.py`, `kernel/claude_login.py` (`HEADLESS_HINT`), `kernel/doctor.py`,
`kernel/service.py` (`query`, `state_of`), `guard/__main__.py` (`systemd`), `guard/logic.py`.
Tests: `tests/test_egress.py` (new), `tests/test_linux_launcher.py`, `tests/test_linux_isolation.py` (Linux only),
`tests/test_claude_login.py`, `tests/test_service.py`, `tests/test_guard.py`. VM script: `docs/linux/vm-test.sh`.

## Context

The owner decided that the first product version runs on macOS and Linux. On Linux the Kernel ran only OpenCode:
the sandbox (bubblewrap, ADR-0030) has no network, Linux has no keychain, and Claude Code was refused by name in
`config.startable`. The scoping plan (decision-maker/linux-plan.md) split the work into slices. S1 (Python 3.10)
and S3 (no built-in proxy address) were already merged; this ADR records S2 and S4 to S7.

## Decision

1. **S2, a harder sandbox, probed before a Run.**
   - `bwrap_base` adds `--unshare-user --disable-userns` when `bwrap --version` says 0.8 or newer. Then nothing in
     the sandbox can make a user namespace of its own. Older bubblewrap still starts, and `sia doctor` notes it.
   - `/tmp` in the sandbox is the instance's own `state/tmp`, bound read-write, instead of a tmpfs. A tmpfs is
     memory, and one agent could fill the machine's memory.
   - Before a Run on Linux, `require_sandbox` starts bwrap once with an instance's flags. It refuses with the fix when
     that fails. On Ubuntu 24.04 (`kernel.apparmor_restrict_unprivileged_userns=1`) the fix is an AppArmor profile
     for `/usr/bin/bwrap` alone, the one Anthropic documents for Claude Code's own sandbox. SIA prints the fix and
     never runs it. Without bubblewrap it says how to install it. Elsewhere it says containers are not supported.
2. **S4, one way out: the egress relay.** The Linux sandbox stays closed. A launch that needs the internet
   (`Launch.egress`) runs behind `agents.EGRESS_BOOT`, which is OpenCode's `GATEWAY_BOOT` with one line changed (the
   program keeps its stdin and the handed-over pipe). The boot listens on `127.0.0.1:8766` inside the sandbox and
   joins each connection to `egress.sock` in the instance's state folder. The program gets
   `HTTPS_PROXY=http://127.0.0.1:8766`. For the length of the start, the Kernel serves that socket with
   `kernel/egress.py`, which allows exactly one thing:
   - `CONNECT <name>:443` for a name in the program's `supply.Program.egress`. The names live in one table; Claude
     Code's is `api.anthropic.com`. The name is compared exactly, in lower case. An address, another port, another
     method, a trailing dot or a longer name is refused.
   - The relay resolves the name itself. It refuses the name when any address is not on the public internet:
     loopback, private, link-local, shared, reserved, benchmark and multicast. For IPv6 it opens only global
     unicast (2000::/3), so every form that carries an IPv4 address is refused: IPv4-compatible `::/96`, the mapped
     and translated `::ffff` forms, and NAT64. So are site-local `fec0::/10` and a 6to4 address whose IPv4 is not
     public.
   - It connects to a vetted address on 443. With a configured proxy it asks for `CONNECT <address>:443`, never
     for a name the program sent. Then it copies bytes both ways and reads none of them, so TLS runs end to end and
     no redirect is followed. A redirect to another host would be another CONNECT, refused.
   - Bounded: an 8 KiB request head, which must all arrive within 10 s (a deadline, however slowly it is sent), 15 s
     to connect, 600 s idle both ways, and 64 tunnels at once. The socket is this user's alone. On Linux it gets
     mode 0600 before bind, never through its path, which could be a link by then.
     The count of refused connections goes into the Run's events (`egress_refused`), without what was asked.
3. **S5, Claude Code on Linux.**
   - *Binary.* `launcher.find` resolves it as on macOS. On Linux `hidden()` means "outside the system folders".
     `bwrap_argv` binds that one file read-only at its own path, and only for a command that runs it.
     A script installed outside the system folders is refused, as on macOS. Auto-update and non-essential traffic
     are off (`DISABLE_AUTOUPDATER`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`), and `CLAUDE_CODE_TMPDIR` is the
     instance's own folder.
   - *Prompt.* It goes on stdin, not in argv: Linux limits one argument to 128 KiB. `claude -p` with no prompt
     reads stdin. `calls.call` passes `Launch.stdin`. On Linux, `sandbox_run` writes stdin from a thread that never
     blocks, so a program that does not read it still ends at the stop switch and its timeout. macOS keeps the
     prompt in argv, and its stdin writing is unchanged.
   - *Login.* Linux has no keychain, so the stored token (`sia claude-login`) is the only way an instance logs
     in. Custody is the same as on macOS:
     - It rests in `<home>/kernel/credentials/claude-oauth-token`, file 0600 in a 0700 folder, which no sandbox
       mounts.
     - It goes into a pipe whose read end only the program gets (`CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`).
     - It is never in argv, in any environment, in a file an agent can read, in events or in logs.
     - `startable` refuses before a Run when the token is missing, with the command to store one.
     - Linux adds two rules, because a program's memory holds its token and a command it runs is the same user.
       - An experimental program starts only where `kernel.yama.ptrace_scope` is 1 or more, which keeps a command
         from reading its parent's memory. Ubuntu's default is 1. Debian's is 0, and the refusal gives the fix.
       - Every command in a Linux sandbox starts behind `launcher.NO_CORE_BOOT`, with a core limit of 0, soft and
         hard. Otherwise a command could raise the limit, signal the program, and read the core file wherever
         `core_pattern` writes it. The hard limit can only be raised again with a privilege the sandbox drops.
       - SIA cannot make the program itself non-dumpable: `prctl(PR_SET_DUMPABLE)` is reset when a program
         starts. Claude Code would have to do that itself. The defence is the hard core limit plus Yama.
   - *Headless login.* `sia claude-login` is unchanged: it wraps `claude setup-token` in a pty. On Linux it first
     says to open the address on any device and paste the code back.
   - *Settings.* The keeper and triage, which run with fewer tools, cannot change their settings on Linux either.
     Their home and its `.claude` folder are mount points, which cannot be renamed or removed. `settings.json` and
     `settings.local.json` are mounted read-only over themselves.
   - *Kernel config.* `program_env` is a macOS setting: it names proxy ports the macOS sandbox opens. On Linux it is
     not applied, because the relay is the one way out.
   - *The opt-in.* `supply.Program.linux` is `yes`, `experimental` or `no`. Claude Code is `experimental`, Codex
     `no`, OpenCode and the stand-ins `yes`. An experimental program starts only with
     `"linux": {"experimental": ["claude-code"]}` in the Kernel config. Without it, `startable` and `sia doctor`
     refuse it and name the setting. With it, `sia doctor` notes that it is unproven. Codex stays refused.
4. **S6, the guard and `sia service` on systemd.**
   - `guard systemd` prints a user `.service` and `.timer`. The service is a oneshot `tick`, with the same `PATH` and
     proxy variables as the launchd job, and the same secrets left out. The timer starts it at once and then every
     60 s. Like `guard launchd`, it prints and installs nothing.
   - The service has `KillMode=process`: a dispatcher the guard restarts outlives the tick, as it outlives the
     launchd job in its own session.
   - The guard lists processes with `ps -eo` on Linux. `guard install` names lsof, which the emergency stop needs.
   - `sia service status` on Linux reads `systemctl --user show`, so it tells "absent", "loaded (last exit)" and
     "running (pid)" apart like launchd.
5. **S7, skipped.** A seccomp deny list needs a compiled filter for each architecture, handed to bwrap on a file
   descriptor by every caller of `sandboxed_argv`. CPU and memory limits need cgroups through `systemd-run --user
   --scope` or a delegated cgroup. Neither can be checked here, and the brief says to skip rather than do it badly.
   It is the next Linux slice after the matrix passes.

## How to prove it

`docs/linux/vm-test.sh` runs inside a throwaway VM (Ubuntu 24.04, Debian 12, Ubuntu 22.04, per the plan's VM spec):

1. plain bwrap and the AppArmor case;
2. the Linux test modules;
3. the whole suite minus the macOS list;
4. no `unshare -U` inside;
5. the relay opens only its hosts;
6. the token arrives through the pipe and appears in no environment and no file the instance can read;
7. a Run end to end with the stand-in agents;
8. `sia service` and the guard timer with `systemctl --user`.

A real login is needed only for the last step: Claude Code answering through the relay. Use a separate token minted
in the VM with `sia claude-login` and revoked afterwards. Never copy the owner's credentials into the VM.

Unproven until then:

- Whether bwrap passes the pipe to the program, so Claude Code reads its token from it.
- Whether Claude Code reads its prompt from stdin with `--resume`.
- Whether its native binary honours `HTTPS_PROXY` through CONNECT.
- Whether `api.anthropic.com` alone is enough. `platform.claude.com` may be needed for a token refresh. If it is,
  add it to `_CLAUDE.egress` and nowhere else.
- Whether Claude Code writes the token anywhere in its home.
- The core-dump attack. A command raises its parent's core limit, then sends it SIGSEGV. It must find no core file
  holding the token. This must hold with `core_pattern` set to `core`, and with the distribution's own pipe helper,
  apport or systemd-coredump. The kernel does not apply the limit to a pipe helper: whether the helper honours it,
  and where it keeps the dump, is the helper's choice. It runs outside the sandbox.
- The AppArmor probe and fix on Ubuntu 24.04.
- The relay socket's mode 0600 given before bind (`fchmod` on the socket).
- `--disable-userns` on each distribution's bubblewrap.
- The mounts that fix the settings files.
- The systemd units, and `ps -eo` on procps.

## Consequences

- **Stricter than macOS.** A Linux agent reaches only its model's API. Its WebFetch tool, package installs and git
  over the network fail. On macOS the proxy reaches everything.
- **Fake-IP DNS is refused.** A proxy setup that resolves names to fake addresses (198.18.0.0/15) has the name
  refused. So does a machine that resolves names only through its proxy. Such a machine needs real DNS for the
  model's host.
- **No IPv6 through NAT64.** The relay opens only IPv6 global unicast, so a machine with IPv6 only and NAT64
  (`64:ff9b::/96`) cannot reach the model's host.
- **Runs do not outlive the dispatcher on Linux.** bwrap's `--die-with-parent` ends them when the dispatcher dies,
  unlike macOS. The next dispatcher resumes them as stopped Runs (ADR-0033).
- **Protected files.** This is an operator change to:
  - credentials files: `kernel/launcher.py`, `kernel/login_check.py`, `kernel/claude_login.py`;
  - gate files: `kernel/agents.py`, `kernel/supply.py`, `kernel/config.py`, `kernel/sandbox_run.py`,
    `kernel/calls.py`, `kernel/doctor.py`, `kernel/core_review.py`, `kernel/kernel_line.py`, and the new
    `kernel/egress.py`, added to the gate's lists;
  - guard files: `guard/`, `kernel/service.py`;
  - pinned tests.
