#!/usr/bin/env python3
"""Follow the README on a clean home, and fail loudly at the first step that does not work as written.

    python3 tests/clean_home.py [--ref HEAD] [--transcript FILE] [--keep]

In a throwaway folder with an empty HOME, it runs the shell blocks of the README's Install, Your first Run and
Upgrade sections, line by line in one bash, from a release tag of this repository: install, `sia init`, doctor, onboard
a scratch git repository as ~/code/my-app, add an Order, approve it, serve it to a finished Run, pull the result, then
upgrade to a second release and go back. It changes only what deviations() lists, and says so in the
transcript. Needs Python 3.10+, git and bash; no network, no agent login, no plan usage. Not part of the unit tests:
run it by hand before a release (docs/operator-guide.md, Releases).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SECTIONS = ("Install", "Your first Run", "Upgrade")
URL = "https://github.com/William2333ZZ/sia.git"
APP = {"app.py": 'import sys\n\n\ndef add(a, b):\n    return a + b\n\n\nif __name__ == "__main__":\n'
                 "    print(add(*map(int, sys.argv[1:3])))\n",
       "test_app.py": "import unittest\n\nfrom app import add\n\n\nclass Add(unittest.TestCase):\n"
                      "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"}
ORDER = ("Add a --version flag to app.py that prints 1.0. Done when `python3 app.py --version` prints 1.0 and a test "
         "says so.\n")
CHANGED = {"app.py": 'import sys\n\n\ndef add(a, b):\n    return a + b\n\n\nif __name__ == "__main__":\n'
                     '    print("1.0" if sys.argv[1:] == ["--version"] else add(*map(int, sys.argv[1:3])))\n',
           "test_version.py": "import subprocess\nimport sys\nimport unittest\n\n\nclass Version(unittest.TestCase):\n"
                              "    def test_version(self):\n        out = subprocess.run([sys.executable, 'app.py', "
                              "'--version'], capture_output=True, text=True).stdout\n"
                              "        self.assertEqual(out.strip(), '1.0')\n"}
NOTE = "What changed: app.py takes --version. Why: the Order asked. Evidence: test_version.py passes.\n"
FAKE_AGENT = {"adapter": "fake", "behaviors": {
    "implementer": {"turns": [{"result": {"skill": "implement", "args": "do the Order"}},
                              {"write_files": CHANGED, "commit": "Add a --version flag",
                               "result": {"handoff": "review"}},
                              {"result": {"done": "done"}}]},
    "reviewer": {"turns": [{"result": {"verdict": "pass", "report": "good"}, "write_files": {"change-note.md": NOTE}},
                           {"result": {"done": True}}]}}}


def deviations(t: Path, old: str, new: str) -> list[tuple[re.Pattern, object, str]]:
    """(README line, how the line is changed or what is added around it, why). The only changes to the README."""
    def me(*argv) -> str:
        return " ".join(shlex.quote(str(x)) for x in (sys.executable, __file__, *argv))
    return [
        (re.compile(re.escape(URL)), lambda run: run.replace(URL, (t / "sia.git").as_uri()),
         f"the clone comes from a copy of this repository with v{old} tagged, not from GitHub"),
        (re.compile(r"^sia init "), lambda run: f"{run}\n{me('--fake-agent')} \"$SIA_HOME/kernel/config.json\"",
         "then the agent program becomes the test suite's fake one (kernel/fake_agent.py): no login, no plan usage"),
        (re.compile(r"^sia doctor$"), lambda run: "sia doctor --no-login-check",
         "the fake agent has no login to check"),
        (re.compile(r"^sia claude-login$"), lambda run: ": skipped", "the fake agent needs no Claude login"),
        (re.compile(r"--body-file order\.md"), lambda run: f"{me('--write', 'order.md')}\n{run}",
         "order.md is written first, with the Order's text"),
        (re.compile(r"^sia serve --until-idle$"), lambda run: f"{run}\nsia status | grep '^- Result: done$' >/dev/null",
         "then the Run must be done"),
        (re.compile(r"^git -C ~/code/my-app pull "),
         lambda run: f"{run}\ntest \"$(cd ~/code/my-app && python3 app.py --version)\" = 1.0",
         "then the change must be in ~/code/my-app"),
        (re.compile(r"^git fetch --tags$"), lambda run: f"{me('--cut', t, old, new)}\n{run}",
         f"first the next release, v{new}, is cut in the copy of the repository"),
        (re.compile(r"<tag>"), lambda run: f"{run.replace('<tag>', f'v{new}')}\nWANT={new}", f"<tag> is v{new}"),
        (re.compile(r"^sia switch-kernel --back$"), lambda run: f"{run}\nWANT={old}", f"then SIA {old} is expected"),
        (re.compile(r"^sia --version$"),
         lambda run: f"{run}\nsia --version | grep \"^SIA $WANT (Kernel \" >/dev/null",
         "then it must name the release switched to"),
    ]


def readme_lines(readme: str) -> list[str]:
    """The command lines of the bash blocks in SECTIONS, in order; a line ending in a backslash joins the next."""
    out, section, block = [], "", False
    for line in readme.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.strip().startswith("```"):
            block = not block and line.strip() == "```bash" and section in SECTIONS
        elif block and line.strip() and not line.strip().startswith("#"):
            if out and out[-1].endswith("\\"):
                out[-1] = out[-1][:-1] + line.strip()
            else:
                out.append(line.strip())
    missing = [s for s in SECTIONS if f"## {s}\n" not in readme + "\n"]
    if missing or not out:
        sys.exit(f"clean_home: the README has no {', '.join(missing) or 'bash blocks'} section(s) to follow")
    return out


def bash_script(lines: list[str], rules) -> tuple[str, list[str]]:
    """One bash script: each README line announced, then run; the first failure names its step and stops."""
    body = ["set -eo pipefail", "shopt -s expand_aliases",
            "trap 'code=$?; printf \"\\nFAILED at README step %s (exit %s): %s\\n\" \"$N\" \"$code\" \"$STEP\"; "
            "exit $code' ERR"]
    used = []
    for n, line in enumerate(lines, 1):
        run = line
        for pattern, change, why in rules:
            if pattern.search(line):
                used.append(f"step {n}: {why}")
                run = change(run)
        body += [f"N={n}; STEP={shlex.quote(line)}", f"printf '\\n[%s] $ %s\\n' {n} {shlex.quote(line)}",
                 *(f"printf '    (script) $ %s\\n' {shlex.quote(x)}" for x in run.splitlines() if x != line), run]
    return "\n".join(body + ["printf '\\nEvery README step worked as written.\\n'"]) + "\n", used


def git(*args, cwd: Path | None = None) -> str:
    return subprocess.run(["git", "-c", "user.name=clean-home", "-c", "user.email=clean-home@example.invalid", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def version_at(ref: str) -> str:
    m = re.search(r'^VERSION = "([^"]+)"$', git("-C", str(REPO), "show", f"{ref}:kernel/kernels.py"), re.M)
    return m.group(1) if m else sys.exit("clean_home: kernel/kernels.py names no VERSION at " + ref)


def bumped(version: str) -> str:
    head, last = version.rsplit(".", 1)
    return f"{head}.{int(last) + 1}"


def prepare(t: Path, ref: str, old: str) -> Path:
    """An empty HOME with a scratch project in ~/code/my-app, and a copy of this repository with v<old> at ref."""
    home = t / "home"
    app = home / "code" / "my-app"
    app.mkdir(parents=True)
    for name, text in APP.items():
        (app / name).write_text(text)
    git("init", "-q", "-b", "main", cwd=app)
    git("add", "-A", cwd=app)
    git("commit", "-q", "-m", "my app", cwd=app)
    git("clone", "-q", "--bare", "--no-tags", str(REPO), str(t / "sia.git"))
    git("-C", str(t / "sia.git"), "fetch", "-q", str(REPO), ref)
    git("-C", str(t / "sia.git"), "tag", "-f", f"v{old}", "FETCH_HEAD")
    return home


def cut(t: Path, old: str, new: str) -> None:
    """The next release in the copy: VERSION bumped in one commit on top of v<old>, tagged v<new>."""
    work = t / "next"
    git("clone", "-q", "--branch", f"v{old}", str(t / "sia.git"), str(work))
    f = work / "kernel" / "kernels.py"
    f.write_text(re.sub(r'^VERSION = "[^"]+"$', f'VERSION = "{new}"', f.read_text(), count=1, flags=re.M))
    git("commit", "-q", "-am", f"Release {new}", cwd=work)
    git("tag", f"v{new}", cwd=work)
    git("push", "-q", "origin", f"v{new}", cwd=work)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--ref", default="HEAD", help="the commit to install as the current release (default HEAD)")
    p.add_argument("--transcript", help="also write everything shown to this file")
    p.add_argument("--keep", action="store_true", help="keep the throwaway folder")
    p.add_argument("--fake-agent", help=argparse.SUPPRESS)
    p.add_argument("--write", help=argparse.SUPPRESS)
    p.add_argument("--cut", nargs=3, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.fake_agent:  # the steps the script adds, run from inside the bash
        cfg = json.loads(Path(a.fake_agent).read_text())
        Path(a.fake_agent).write_text(json.dumps({**cfg, "agent": FAKE_AGENT}, indent=2) + "\n")
        return 0
    if a.write:
        Path(a.write).write_text(ORDER)
        return 0
    if a.cut:
        cut(Path(a.cut[0]), a.cut[1], a.cut[2])
        return 0

    old = version_at(a.ref)
    new = bumped(old)
    t = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clean-home-")))
    home = prepare(t, a.ref, old)
    rules = deviations(t, old, new)
    readme = (REPO / "README.md").read_text()  # as it is now, so an uncommitted break fails too
    script, used = bash_script(readme_lines(readme), rules)
    (t / "readme.sh").write_text(script)
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "en_US.UTF-8",
           **{k: os.environ[k] for k in ("TMPDIR", "USER", "LOGNAME") if k in os.environ}}
    head = [f"clean_home: README.md as in {REPO}, code of {git('-C', str(REPO), 'rev-parse', '--short', a.ref)}, on "
            f"{sys.platform}, Python {sys.version.split()[0]}, {git('--version')}",
            f"throwaway folder {t}; HOME={home}", "", "What differs from the README, and why:",
            *(f"  - {x}" for x in used), ""]
    out = open(a.transcript, "w") if a.transcript else None
    show = (lambda text: (sys.stdout.write(text), out and out.write(text), sys.stdout.flush()))
    show("\n".join(head) + "\n")
    run = subprocess.Popen(["bash", "--noprofile", "--norc", str(t / "readme.sh")], cwd=home, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in run.stdout:
        show(line)
    code = run.wait()
    show(f"\nclean_home: {'passed' if code == 0 else f'FAILED (exit {code})'}\n")
    if out:
        out.close()
    if code == 0 and not a.keep:
        shutil.rmtree(t, ignore_errors=True)
    elif code:
        print(f"clean_home: the throwaway folder is kept for a look: {t}", file=sys.stderr)
    return 0 if code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
