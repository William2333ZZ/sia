# ADR-0031: The service manager keeps `sia serve` running; a deliberate stop is a mark on disk

Status: proposed (2026-12-11). Code: `kernel/service.py`, `sia service install|uninstall|status`.

Amended by ADR-0033: SIGTERM is no longer handled like `sia stop`. A Run it stops is marked `service` and carries
on by itself at the next start. `sia service uninstall` therefore stops the job's Runs through `Kernel.stop`
first, so they wait for a person as before; the `sia stop` mark also holds Runs that started before it.

## Context

The operator's count on the live home: `sia serve` was started by hand 56 times, resumed 15 times and unpaused
16 times. Nothing restarts the dispatcher after a crash, a reboot or a logout. The guard (ADR-0023) starts a
dispatcher only after it rolls a Kernel back.

What the code does today:

- `serve` exits 0 after `sia stop` when no Run is paused, and 3 when some are. It exits 2 when it refuses to
  start (broken config, the run lock held by another dispatcher, a failed login check). A crash ends it with 1 or a
  signal. SIGTERM is handled like `sia stop`.
- A Kernel switch does not exit the dispatcher. It re-executes itself in place (`kernels.reexec`, `os.execv`, same
  process id). Every command started from an entry `bin/sia` is handed to the current Kernel (`kernels.hand_over`).
- When `sia stop` is done, the dispatcher deletes the stop switch `kernel/state/stop`. So nothing on disk says
  "stopped on purpose", except `kernel/guard/stopped` when the guard is installed.

## Decision

1. **One command each.** `sia service install` writes a launchd agent on macOS
   (`~/Library/LaunchAgents/sia.serve.<home>.plist`, loaded into `gui/<uid>`) or a systemd user unit on Linux
   (`~/.config/systemd/user/sia-serve-<home>.service`), and starts it. `sia service uninstall` unloads and removes it.
   `sia service status` says whether it is installed, whether it runs, and what holds it back. The job runs
   `<python> <installing Kernel>/bin/sia --home <home> serve` in the home, with `SIA_SERVICE=1`, the installing
   terminal's `PATH` and proxy variables (the guard's filter: no value with a user name and password), and its log
   at `<home>/kernel/service/serve.log`.
2. **Restart only after a failure, at most once a minute.** launchd `KeepAlive = {SuccessfulExit: false}` and
   `ThrottleInterval = 60`; systemd `Restart=on-failure` and `RestartSec=60`. Exit 0 stays down. A dying dispatcher
   does not take the Runs' processes with it (`AbandonProcessGroup`, `KillMode=process`). The next dispatcher adopts
   them, as it already does after a crash.
3. **The stop rule is a mark, not an exit code.** `sia stop` writes `kernel/service/stopped` before it stops
   anything, even when nothing runs: the job may be waiting to restart a dispatcher that just died. The guard's
   `kernel/guard/stopped` counts too. A serve with `SIA_SERVICE=1` checks both marks first thing in `kernel/cli.py`
   and exits 0 if either exists, so the manager leaves it down, across reboots as well. Only `sia service install`
   lifts the first mark. Only a person's `guard resume` lifts the second. A serve started by hand ignores both.
4. **The entry survives a Kernel switch.** The job names the Kernel copy that installed it. Store copies are never
   deleted. At every start that copy hands serve to the current Kernel. The hold check runs in the installing copy,
   before the hand-over, so a switch back to a Kernel older than this ADR cannot skip the stop rule.
5. **Install never restarts a running dispatcher.** Reloading would pause every Run. Install reloads the job only
   when the job is not running. A changed job applies from its next start.
6. **Only the operator runs `launchctl` or `systemctl`.** `serve`, the keeper and Runs never call `kernel/service.py`.
   This keeps ADR-0023's line that Kernel processes do not change system settings on their own. The file is in the
   core list, in the guard class and on the way-back list: no Kernel Line candidate can make the service ignore the
   emergency stop.

## Considered Options

- **Exit code alone.** Rejected. A stop with paused Runs exits 3 and would be restarted. The guard's hard stop can
  end serve with SIGKILL. A reboot starts the job however it last ended.
- **Always keep alive (`KeepAlive=true`, `Restart=always`) and check the mark.** Rejected. While stopped, the
  manager would start a process every minute, indefinitely.
- **launchd `PathState`, systemd `ConditionPathExists=!`.** Rejected. launchd ORs its keep-alive conditions, so two
  marks cannot be required together, and the two managers would get two mechanisms. One check in the entry behaves
  the same on both and runs in tests without either manager.
- **The check in the current Kernel only, after the hand-over.** Rejected because of item 4.
- **A shell wrapper in the job.** Same effect as item 3, but the rule would live in shell text inside a plist and a
  unit, with two quoting schemes.

## Consequences

- After a crash, serve is back within a minute. After a login or a reboot it starts at login on macOS. On Linux it
  starts at boot once a person runs `loginctl enable-linger <user>` (a system setting SIA does not change).
- After `sia stop`, `sia service install` brings it back. With the guard installed, `sia stop` also leaves the
  guard's mark, so the order is `guard resume`, then `sia service install`.
- A dispatcher started by hand, or by the guard after a rollback, holds the run lock. The job's serve is refused
  (exit 2) and retried every minute, and takes over when the other one exits. Each try adds a `start_refused` event.
- A broken Kernel config also exits 2. The job retries every minute and comes up by itself once the config is fixed.
  No Run starts in between, so no plan usage.
- With `parallel_attempts` 1, serve exits 0 when the queue is empty, and the job stays down until the next login.
- A crash loop cannot burn the plan: at most one start a minute, and every start passes the same dispatch gates
  (ADR-0021) and seat limits. Adopted Runs count against the seats.
- `sia service uninstall` sends SIGTERM to the job's serve, which pauses the running Runs. (ADR-0033: it first
  stops them the way `sia stop` does, so they wait for a person.)
- The job names the Python that ran install (`sys.executable`, as the guard's job does). On a Homebrew Mac that is a
  versioned path such as `/opt/homebrew/opt/python@3.15/bin/python3.15`. If that Python is removed, run
  `sia service install` again.

## Left out

- Resuming Runs paused by a stop, a logout or a reboot. That is a separate unit.
- Changes to the guard's rollback restart. It still starts its own serve outside the job.
- Waiting for the plan window. A separate unit.
- A burst limit (give up after N crashes). The throttle is the only limit.
- Real `launchctl` and `systemctl` runs. The tests use a stand-in runner. Unverified: the `launchctl print` output
  format that `status` parses, that launchd counts a signal death as a failure, and `ProcessType = Interactive`.
