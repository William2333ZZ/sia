#!/usr/bin/env python3
"""Follow the README on a clean home, and fail loudly at the first step that does not work as written.

    python3 tests/clean_home.py [--ref HEAD] [--transcript FILE] [--keep] [--seed-version N | --old-seed]

It first refuses a commit whose seed is not the newest version of SIA's own part, or not whole (`bin/seed check`), so no
release gives a new home an old one unless you name that version.

In a throwaway folder with an empty HOME, it runs the shell blocks of FOLLOWED, line by line in one bash: install SIA,
`sia demo`, `sia start` on a scratch git repository in ~/code/my-app, with a person's answers typed in a
terminal, and the commands that `sia start` prints for the first Order: add it, approve it, serve it to a finished Run,
bring the result into the folder. Then it upgrades to a second release and goes back, and sets up the home again by hand. It changes only
what deviations() lists, and says so in the transcript. Needs Python 3.10+, git, bash, openssl and a C compiler (cc), and
the network only for the seed; no agent login, no plan usage. Not part of the unit tests: run it by hand before a release
(docs/operator-guide.md, Releases).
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
sys.path.insert(0, str(REPO))
from kernel import demo  # noqa: E402 - its sample project, Order and scripted work are this check's too
from tests import model_service  # noqa: E402

FOLLOWED = (("README.md", ("Try it", "Use it on your project")), ("docs/operator-guide.md", ("Upgrade",)),
            ("docs/operator-guide.md", ("Set up by hand",)))
URL = "https://codeload.github.com/William2333ZZ/sia/tar.gz/master"
FAKE_AGENT = {**demo.AGENT, "adapter": "fake"}  # it stands in for the program that a new home names
# The agent program while SIA is set up: tests/model_service.py's, which works with the made-up model service there. In C,
# because the sandbox opens an installed program only when it is native.
PROGRAM = f"""
#include <unistd.h>
int main(int n, char **a) {{
    char *v[n + 3];
    v[0] = {json.dumps(sys.executable)}; v[1] = "-c"; v[2] = {json.dumps(model_service.PROGRAM)};
    for (int i = 1; i <= n; i++) v[i + 2] = a[i];
    return execv(v[0], v);
}}
"""


def deviations(t: Path, old: str, new: str) -> list[tuple[re.Pattern, object, str]]:
    """(a line, how it is changed or what is added around it, why). The only changes to what the documents say."""
    def me(*argv) -> str:
        return " ".join(shlex.quote(str(x)) for x in (sys.executable, __file__, *argv))

    def typed(answers, command: str) -> str:
        return f"{shlex.join([sys.executable, str(REPO / 'tests/at_terminal.py'), json.dumps(answers)])} {command}"
    model = [("The service's base URL", (t / "address").read_text()), ("The API key, or", model_service.KEY),
             ("The model's name", model_service.MODEL), ("tokens a Run may use", "20"), ("tokens a day", "100")]
    answers = [("Where?", ""), ("Minutes", "60"), *model, ("Which command", "python3 -m unittest"), ("Connect it?", "y"),
               ("Keep SIA running", "n"), ("among your apps", "n")]  # the last one only where there are apps
    return [
        (re.compile(re.escape(URL)),
         lambda run: "\n".join((f"{me('--archive', t, old, new)}", run.replace(URL, (t / "sia.tar.gz").as_uri()),
                                'export PATH="$HOME/.local/bin:$PATH"')),
         f"the archive comes from a copy of this repository, not from GitHub: v{old} the first time, then the next "
         f"release, v{new}. The export stands for a new terminal, which the installer sets up"),
        (re.compile(r"^sia demo$"), lambda run: f"{run} --yes", "nobody is here to approve the demo's Order"),
        (re.compile(r"^sia start "),
         lambda run: "\n".join((f"{typed(answers, run)} | tee {t / 'start.txt'}",
                                f"{me('--printed', t, old, new)} > {t / 'order.sh'}", f". {t / 'order.sh'}")),
         "the answers are typed in a terminal, a no to keeping SIA running among them. The agent program and its model are "
         "stand-ins: no plan usage. Then the script "
         "runs the commands it printed, but for `sia open`, which keeps a page open"),
        (re.compile(r"^sia cursor-login$"), lambda run: typed(model, run),
         "the answers are typed in a terminal, for the same stand-ins"),
        (re.compile(r"^sia init "), lambda run: f'rm -rf "$SIA_HOME"\n{run}',
         "the home that `sia start` made is deleted first, to set up again by hand"),
        (re.compile(r"--body-file order\.md"),
         lambda run: f"{me('--fake-agent')} \"${{SIA_HOME:-$HOME/sia-home}}/kernel/config.json\"\n{me('--write', 'order.md')}\n{run}",
         "first the agents become the test suite's fake one (kernel/fake_agent.py), and order.md is written"),
        (re.compile(r"^sia serve --until-idle$"), lambda run: f"{run}\nsia status --all | grep '^- Result: done$' >/dev/null",
         "then the Run must be done"),
        (re.compile(r"^sia project bring "),
         lambda run: f"{run}\ntest \"$(cd ~/code/my-app && python3 app.py --version)\" = 1.0",
         "then the change must be in ~/code/my-app"),
        (re.compile(r"^sia switch-kernel$"), lambda run: f"{run}\nWANT={new}", f"then SIA {new} is expected"),
        (re.compile(r"^sia switch-kernel --back$"), lambda run: f"{run}\nWANT={old}", f"then SIA {old} is expected"),
        (re.compile(r"^sia --version$"),
         lambda run: f"{run}\nsia --version | grep \"^SIA $WANT (Kernel \" >/dev/null",
         "then it must name the release switched to"),
    ]


def command_lines(text: str, sections) -> list[str]:
    """The command lines of the bash blocks in sections, in order; a line ending in a backslash joins the next."""
    out, section, block = [], "", False
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.strip().startswith("```"):
            block = not block and line.strip() == "```bash" and section in sections
        elif block and line.strip() and not line.strip().startswith("#"):
            if out and out[-1].endswith("\\"):
                out[-1] = out[-1][:-1] + line.strip()
            else:
                out.append(line.strip())
    missing = [s for s in sections if f"\n## {s}\n" not in text]
    if missing or not out:
        sys.exit(f"clean_home: no {', '.join(missing) or 'bash blocks'} section(s) to follow")
    return out


def printed(t: Path) -> list[str]:
    """The commands for the first Order, at the end of what `sia start` showed. The last one opens the page."""
    end = (t / "start.txt").read_text().split("6. Your first Order")[1]
    *commands, watch = [x.strip() for x in end.splitlines() if x.startswith("    ")]
    return commands if watch.endswith(" open") else sys.exit(f"clean_home: the last command is not `sia open`: {watch}")


def steps(lines: list[str], rules) -> tuple[list[str], list[str]]:
    """Bash that announces each line, then runs it, and what differs from the lines and why."""
    body, used = [], []
    for n, line in enumerate(lines, 1):
        run = line
        for pattern, change, why in rules:
            if pattern.search(line):
                used.append(f"step {n}: {why}")
                run = change(run)
        body += [f"N={n}; STEP={shlex.quote(line)}", f"printf '\\n[%s] $ %s\\n' {n} {shlex.quote(line)}",
                 *(f"printf '    (script) $ %s\\n' {shlex.quote(x)}" for x in run.splitlines() if x != line), run]
    return body, used


def bash_script(lines: list[str], rules) -> tuple[str, list[str]]:
    """One bash script of all the steps; the first failure names its step and stops."""
    body, used = steps(lines, rules)
    return "\n".join(["set -eo pipefail", "shopt -s expand_aliases",
                      "trap 'code=$?; printf \"\\nFAILED at step %s (exit %s): %s\\n\" \"$N\" \"$code\" \"$STEP\"; "
                      "exit $code' ERR", *body, "printf '\\nEvery step worked as written.\\n'"]) + "\n", used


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
    """A HOME with the agent program's stand-in and a scratch project in ~/code/my-app, and a copy of this repository with
    v<old> at ref."""
    home = t / "home"
    program = home / ".local" / "bin" / "agent-host"
    program.parent.mkdir(parents=True)
    subprocess.run(["cc", "-x", "c", "-", "-o", str(program)], input=PROGRAM, text=True, check=True)
    app = home / "code" / "my-app"
    app.mkdir(parents=True)
    for name, text in demo.PROJECT.items():
        (app / name).write_text(text)
    git("init", "-q", "-b", "main", cwd=app)
    git("add", "-A", cwd=app)
    git("commit", "-q", "-m", "my app", cwd=app)
    git("clone", "-q", "--bare", "--no-tags", str(REPO), str(t / "sia.git"))
    git("-C", str(t / "sia.git"), "fetch", "-q", str(REPO), ref)
    git("-C", str(t / "sia.git"), "tag", "-f", f"v{old}", "FETCH_HEAD")
    return home


def archive(t: Path, old: str, new: str) -> None:
    """What GitHub gives for the copy: v<old> the first time, and after that the next release, cut then."""
    first = not (t / "sia.tar.gz").exists()
    if not first:
        cut(t, old, new)
    git("-C", str(t / "sia.git"), "archive", "--format=tar.gz", "--prefix=sia-master/", "-o", str(t / "sia.tar.gz"),
        f"v{old if first else new}")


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
    seed = p.add_mutually_exclusive_group()
    seed.add_argument("--seed-version", help="release with this version of SIA's own part, though SIA has made newer ones")
    seed.add_argument("--old-seed", action="store_true", help="skip the seed's check: a trial, not a release")
    p.add_argument("--fake-agent", help=argparse.SUPPRESS)
    p.add_argument("--write", help=argparse.SUPPRESS)
    p.add_argument("--archive", nargs=3, help=argparse.SUPPRESS)
    p.add_argument("--printed", nargs=3, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.fake_agent:  # the steps the script adds, run from inside the bash
        cfg = json.loads(Path(a.fake_agent).read_text())
        Path(a.fake_agent).write_text(json.dumps({**cfg, "agent": FAKE_AGENT}, indent=2) + "\n")
        return 0
    if a.write:
        Path(a.write).write_text(demo.ORDER)
        return 0
    if a.archive:
        archive(Path(a.archive[0]), a.archive[1], a.archive[2])
        return 0

    if a.printed:
        t = Path(a.printed[0])
        body, used = steps(printed(t), deviations(t, *a.printed[1:]))
        said = "\n".join(["", "What `sia start` printed comes next, with steps of its own. What differs, and why:",
                          *(f"  - {x}" for x in used)])
        print("\n".join([f"printf '%s\\n' {shlex.quote(said)}", *body]))
        return 0

    named = ("--version", a.seed_version) if a.seed_version else ()
    if not a.old_seed and subprocess.run([sys.executable, str(REPO / "bin" / "seed"), "check", a.ref, *named]).returncode:
        print("clean_home: FAILED: a release needs the newest seed, or --seed-version with the one it holds", file=sys.stderr)
        return 1
    old = version_at(a.ref)
    new = bumped(old)
    t = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clean-home-", dir="/tmp")))  # short, as a home's path has to be
    model_service.certify(t / "certificate")
    (t / "address").write_text(model_service.Service(certificate=t / "certificate").address)
    home = prepare(t, a.ref, old)
    rules = deviations(t, old, new)
    lines = [x for file, sections in FOLLOWED  # each as it is now, so an uncommitted break fails too
             for x in command_lines((REPO / file).read_text(), sections)]
    script, used = bash_script(lines, rules)
    (t / "readme.sh").write_text(script)
    (t / "tmp").mkdir()  # the demo's folder goes in it, and away with the rest
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "en_US.UTF-8",
           "TMPDIR": str(t / "tmp"), "SSL_CERT_FILE": str(t / "certificate"), **{k: os.environ[k] for k in ("USER", "LOGNAME") if k in os.environ}}
    head = [f"clean_home: {' and '.join(dict.fromkeys(f for f, _ in FOLLOWED))} as in {REPO}, code of "
            f"{git('-C', str(REPO), 'rev-parse', '--short', a.ref)}, on "
            f"{sys.platform}, Python {sys.version.split()[0]}, {git('--version')}",
            f"throwaway folder {t}; HOME={home}", "", "What differs from what they say, and why:",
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
