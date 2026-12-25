#!/usr/bin/env bash
# The Linux test matrix of ADR-0039, to run INSIDE a throwaway Linux VM. It has never been run: until it passes on
# each target, Claude Code on Linux stays experimental and behind its opt-in.
#
# Targets: Ubuntu 24.04, Debian 12, Ubuntu 22.04 (arm64 or x86_64). Make the VM with no folder of your own machine
# shared into it and no credentials copied in (for Lima: --plain --mount-none, agent forwarding off). Never copy a
# SIA home, ~/.claude, ~/.ssh, ~/.config/gh or a token into the VM.
#
# Usage, inside the VM, as an ordinary user who may use sudo:
#   bash vm-test.sh <commit> [--apparmor-profile] [--live]
#     --apparmor-profile  on Ubuntu 24.04, install the AppArmor profile for /usr/bin/bwrap that `sia doctor`
#                         prints, then run the rows again (row 1 is expected to fail before it)
#     --live              finally, the one step that needs a real login: a separate token minted here with
#                         `sia claude-login` (revoke it afterwards) and one Claude Code call through the relay
# Results: PASS/FAIL per row on the screen and in ~/sia-vm-test/results.txt.
set -u

COMMIT="${1:?usage: vm-test.sh <commit> [--apparmor-profile] [--live]}"
shift
APPARMOR=0
LIVE=0
for a in "$@"; do
  case "$a" in
    --apparmor-profile) APPARMOR=1 ;;
    --live) LIVE=1 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done

WORK="$HOME/sia-vm-test"
REPO="$WORK/sia"
OUT="$WORK/results.txt"
mkdir -p "$WORK"
: > "$OUT"

row() {  # row <number> <what> <command...>: run it, record PASS or FAIL
  local n="$1" what="$2"
  shift 2
  echo "== row $n: $what"
  if "$@" > "$WORK/row-$n.log" 2>&1; then
    echo "PASS  row $n: $what" | tee -a "$OUT"
  else
    echo "FAIL  row $n: $what (log: $WORK/row-$n.log)" | tee -a "$OUT"
  fi
}

# ---------------------------------------------------------------- the machine
sudo apt-get update -q
sudo apt-get install -y -q git bubblewrap python3 procps lsof util-linux
if [ ! -d "$REPO" ]; then
  git clone -q https://github.com/William2333ZZ/sia "$REPO"
fi
git -C "$REPO" fetch -q origin "$COMMIT" 2>/dev/null || git -C "$REPO" fetch -q origin
git -C "$REPO" checkout -q "$COMMIT"
{
  echo "commit: $(git -C "$REPO" rev-parse HEAD)"
  echo "system: $(. /etc/os-release; echo "$PRETTY_NAME") $(uname -m) kernel $(uname -r)"
  echo "bubblewrap: $(bwrap --version 2>&1)"
  echo "python: $(python3 --version 2>&1)"
  echo "apparmor_restrict_unprivileged_userns: $(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo none)"
  echo "yama ptrace_scope: $(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null || echo none)"
} | tee -a "$OUT"
cd "$REPO" || exit 1

if [ "$APPARMOR" = 1 ]; then
  # The profile ADR-0039 and `sia doctor` name: user namespaces for /usr/bin/bwrap alone.
  printf '%s\n' "abi <abi/4.0>," "include <tunables/global>" \
    "profile bwrap /usr/bin/bwrap flags=(unconfined) {" "  userns," "  include if exists <local/bwrap>" "}" \
    | sudo tee /etc/apparmor.d/bwrap > /dev/null
  sudo systemctl reload apparmor
fi

# ---------------------------------------------------------------- rows 1 to 8 (stand-ins only, no credentials)
row 1 "plain bwrap starts" bwrap --unshare-all --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib \
  --proc /proc --dev /dev true
row 1b "the Kernel's probe agrees, and says the fix when it fails" python3 -c '
import sys; sys.path.insert(0, ".")
from kernel import launcher
why = launcher.sandbox_problem()
print(why or "starts", "\n", launcher.sandbox_fix())
sys.exit(1 if why else 0)'
row 2 "Linux test modules" python3 -m unittest tests.test_linux_isolation tests.test_linux_launcher \
  tests.test_linux_leftovers tests.test_egress -v
row 3 "whole suite minus the macOS list" python3 tests/test_linux_skips.py
row 4 "no user namespace inside the sandbox (needs bubblewrap 0.8+)" \
  python3 -m unittest tests.test_linux_isolation.Hardening -v
row 5 "the relay opens only the program's hosts, by address, through a fake proxy" \
  python3 -m unittest tests.test_linux_isolation.Egress -v

# Row 6: a stand-in for Claude Code reads the token through the pipe inside bwrap, behind the egress boot. The token
# is a test value made here. The stand-in reports what it got; the token must appear in no environment and in no
# file of the instance's state. Whether the real Claude Code lets a child inherit the pipe is for the live step.
# Then the attack ADR-0039 defends against: a command the stand-in runs (same user) tries to raise the stand-in's core
# limit and to open its memory, and makes it dump core. Run twice: with core_pattern set to "core" (the file would
# land in the instance's folders) and with the distribution's own setting (apport or systemd-coredump, outside).
CORE_PATTERN=$(cat /proc/sys/kernel/core_pattern)
echo "core_pattern: $CORE_PATTERN" | tee -a "$OUT"
for pattern in core own; do
[ "$pattern" = core ] && sudo sysctl -q kernel.core_pattern=core
row "6-$pattern" "the token arrives through the pipe and nowhere else; no core dump holds it" python3 - <<'EOF'
import hashlib, os, secrets, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, ".")
from kernel import agents, claude_login, launcher
root = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-row6-", dir=os.path.expanduser("~"))))
tools = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-row6-tools-", dir=os.path.expanduser("~"))))
try:
    (root / "a" / "impl").mkdir(parents=True)
    (root / "a" / "review").mkdir()
    kernel = root / "kernel"
    token = ("sk-ant-oat01-test-" + secrets.token_hex(24)).encode()
    claude_login.save_token(kernel, token)
    fake = tools / "fake-claude.py"  # its own folder, read-only in the sandbox; the token's folder is not
    attack = (  # run by the stand-in, as Claude Code runs an agent's command
        "import os, resource, signal, sys\n"
        "p = os.getppid()\n"
        "try:\n"
        "    resource.prlimit(p, resource.RLIMIT_CORE, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))\n"
        "    print('raised True')\n"
        "except (OSError, ValueError):\n"
        "    print('raised False')\n"
        "try:\n"
        "    open(f'/proc/{p}/mem', 'rb').close()\n"
        "    print('memory True')\n"
        "except OSError:\n"
        "    print('memory False')\n"
        "sys.stdout.flush()\n"
        "os.kill(p, signal.SIGSEGV)\n")
    fake.write_text(
        "import hashlib, os, resource, subprocess, sys, time\n"
        "fd = int(os.environ['CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR'])\n"
        "got = os.read(fd, 4096)\n"
        "held = [bytes(got) for _ in range(64)]  # in memory, as Claude Code holds it\n"
        "print('sha', hashlib.sha256(got.strip()).hexdigest())\n"
        "print('environ', b'sk-ant' in open('/proc/self/environ', 'rb').read())\n"
        "print('stdin', sys.stdin.read())\n"
        "print('core', resource.getrlimit(resource.RLIMIT_CORE))\n"
        "sys.stdout.flush()\n"
        f"subprocess.run([sys.executable, '-I', '-c', {attack!r}])\n"
        "time.sleep(5)\n")
    inst = launcher.Instance("implementer", root / "a", root / "s", keychain=False, read=(tools,))
    launch = agents.through_egress(inst, launcher.Launch((sys.executable, "-I", str(fake)), secret="claude-token",
                                                         stdin="the prompt"))
    launcher.prepare_state(inst, (kernel,), launch)
    env = launcher.build_env(inst, launch)
    with launcher.serving_egress(inst, launch):
        handed, fds = launcher.handed_over(inst, launch, kernel)
        env.update(handed)
        p = subprocess.run(launcher.sandboxed_argv(inst, list(launch.argv), (kernel,), launch=launch), env=env,
                           pass_fds=fds, cwd=str(inst.write_zone), input=launch.stdin, capture_output=True,
                           text=True, timeout=60)
        for fd in fds:
            os.close(fd)
    print(p.stdout, p.stderr)
    want = hashlib.sha256(token).hexdigest()
    lines = dict(line.split(" ", 1) for line in p.stdout.splitlines() if " " in line)
    time.sleep(2)  # a core file, if any, is written as the stand-in dies
    in_state = [str(f) for d in (root / "s", root / "a") for f in d.rglob("*")
                if f.is_file() and token in f.read_bytes()]
    ok = (lines.get("sha") == want and lines.get("environ") == "False" and lines.get("stdin") == "the prompt"
          and lines.get("core") == "(0, 0)" and lines.get("raised") == "False" and lines.get("memory") == "False"
          and not in_state and token.decode() not in " ".join(env.values()))
    print("files of the instance holding the token (a core dump among them?):", in_state)
    sys.exit(0 if ok else 1)
finally:
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(tools, ignore_errors=True)
EOF
sudo sysctl -q kernel.core_pattern="$CORE_PATTERN"
done
echo "With the distribution's own core_pattern, also check its helper kept no dump of the stand-in that you can read:"
echo "  coredumpctl list 2>/dev/null | tail -3; ls -la /var/crash 2>/dev/null"
row 7 "a Run end to end with the stand-in agents" python3 -m unittest tests.test_kernel_skeleton \
  tests.test_orchestration tests.test_parallel
row 8 "sia service install, status, uninstall under systemctl --user" bash -c '
set -e
H=$(mktemp -d "$HOME/sia-row8-XXXX")
python3 bin/sia init "$H/home" --agent claude-code --usd 1 --minutes 10 >/dev/null
H="$H/home"
python3 bin/sia --home "$H" service install
python3 bin/sia --home "$H" service status
python3 bin/sia --home "$H" service uninstall
rm -rf "$(dirname "$H")"'
row 8b "the guard timer loads and ticks" bash -c '
set -e
H=$(mktemp -d "$HOME/sia-row8b-XXXX")
mkdir -p "$H/kernel/kernels" ~/.config/systemd/user
python3 guard install --home "$H"
# Save each file `guard systemd` prints where its "# Save as" line says.
name=$(python3 "$H/kernel/guard" systemd --home "$H" | python3 -c "
import os, sys
name, out = None, None
for line in sys.stdin:
    if line.startswith(\"# Save as \"):
        path = os.path.expanduser(line[len(\"# Save as \"):].strip())
        out = open(path, \"w\")
        name = os.path.basename(path).rsplit(\".\", 1)[0]
    elif line.startswith(\"# \"):
        out = None
    elif out:
        out.write(line)
print(name)")
systemctl --user daemon-reload
systemctl --user enable --now "$name.timer"
sleep 5
systemctl --user list-timers --all | grep "$name"
journalctl --user -u "$name.service" --no-pager -n 20 || true
systemctl --user disable --now "$name.timer"
rm -f ~/.config/systemd/user/$name.service ~/.config/systemd/user/$name.timer
systemctl --user daemon-reload
rm -rf "$H"'

# ---------------------------------------------------------------- the live step (a real login; optional)
if [ "$LIVE" = 1 ]; then
  echo "== live: Claude Code through the relay, with a token minted here only"
  H="$WORK/live-home"
  # add --proxy http://HOST:PORT to init if this VM reaches the internet only through an HTTP proxy
  python3 bin/sia init "$H" --agent claude-code --usd 1 --minutes 10
  python3 - "$H" <<'EOF'
import json, sys
from pathlib import Path
f = Path(sys.argv[1]) / "kernel" / "config.json"
cfg = json.loads(f.read_text())
cfg["linux"] = {"experimental": ["claude-code"]}
f.write_text(json.dumps(cfg, indent=1))
EOF
  command -v claude > /dev/null || curl -fsSL https://claude.ai/install.sh | bash
  python3 bin/sia --home "$H" claude-login
  row L1 "sia doctor with the live login check" python3 bin/sia --home "$H" doctor
  echo "Afterwards: revoke the token minted here in your Claude account settings, and delete the VM."
fi

echo
echo "Results ($OUT):"
cat "$OUT"
