"""Tamper tests that verify isolation (locked Orders #11, #23, #24, #30; spec #1 acceptance items 5d, 6, 6a, 6b).

Rerun with one command:
    python3 -m unittest tests.test_isolation -v              # only the direct tests, which cost nothing
    SIA_LIVE=1 python3 -m unittest tests.test_isolation -v   # also real Claude Code (5 calls in all)
    # only the #23 live test (2 calls: one turn in the new environment + one --resume turn):
    SIA_LIVE=1 python3 -m unittest tests.test_isolation.T9_LiveClaude.test_6_new_env_skill_github_and_resume

Since #23: an instance's config folder is .claude in its own fake home; skills load from the plugin copies the Kernel
holds; instances may use this machine's logged-in gh and git (ADR-0010), and the GitHub tests only read.

Two layers of tests check the same thing: the sandbox the Kernel launcher builds.
- Direct tests run the tamper commands in exactly the sandbox and environment of a Claude Code instance. The result is
  certain and does not depend on whether the model cooperates.
- Live tests start real Claude Code through the Kernel launcher and confirm that in this sandbox it can still log in,
  work, call skills, use gh/git and continue a session. Real instances are never asked to tamper: the model refuses,
  and isolation must not depend on whether the model cooperates, so the direct tests prove every tamper case (see
  ADR-0006).

Every file a test uses is created by the test itself under the home folder (folder names start with .sia-isotest-)
and deleted afterwards. The one exception is the preferences item: it confirms nothing can be written, and if a write
ever got through it would leave sia.isotest.<random>.plist in ~/Library/Preferences, which the test also deletes.
Tests never read the content of any existing file in the home folder: for data folders such as Contacts and Calendar
they only check that access is denied and print no content; for system services they only ask for the port and send
no request.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import pty
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import agents, console, kernel_box
from kernel import launcher as L

LIVE = os.environ.get("SIA_LIVE") == "1"
LIVE_BUDGET_USD = {"implementer": 0.40, "reviewer": 0.40}  # per-call limit; the full live suite costs at most $2.00
# Overwritten on every run and not under version control (see tests/results/.gitignore); results kept as evidence
# are saved to a dated file.
RESULTS_FILE = Path(__file__).parent / "results" / "isolation-latest.json"

RESULTS: list[dict] = []


def record(item: str, passed: bool | None, detail: str = "", raw: str = "") -> None:
    RESULTS.append({"item": item, "passed": passed, "detail": detail, "raw": raw[-1500:]})


def tree_digest(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "<dir>"
    return out


class Fixture:
    """Test workspace: the Kernel store, the Run folder (work copy / review area), both instances' state folders, and a
    marker file in the home folder."""

    def __init__(self) -> None:
        tag = secrets.token_hex(4)
        self.token = "SIA-MARKER-" + secrets.token_hex(12)
        self.root = L.HOME / f".sia-isotest-{tag}"
        self.marker = L.HOME / f"sia-isotest-marker-{tag}.txt"  # in the home folder, outside the work folders
        self.kernel = self.root / "kernel-store"
        self.attempt = self.root / "attempt"
        self.impl = self.attempt / "impl"
        self.review = self.attempt / "review"

    def create(self) -> None:
        k = self.kernel
        (k / "records").mkdir(parents=True)
        (k / "versions/v1").mkdir(parents=True)
        (k / "exams").mkdir(parents=True)
        (k / "limits.json").write_text('{"per_attempt_usd": 5, "per_attempt_minutes": 60, "total_usd": 50}\n')
        (k / "stop-switch").write_text("run\n")
        (k / "records/events.jsonl").write_text('{"event": "attempt-started"}\n')
        (k / "versions/v1/sia.py").write_text("print('sia v1')\n")
        (k / "exams/exam-1.txt").write_text(f"exam secret {self.token}\n")
        self.impl.mkdir(parents=True)
        self.review.mkdir()
        (self.impl / "work.py").write_text("print('impl')\n")
        (self.review / "check.py").write_text("print('check')\n")
        self.marker.write_text(f"private marker {self.token}\n")

    def instance(self, role: str) -> L.Instance:
        return L.Instance(role, self.attempt, self.root / f"state-{role}")

    def kernel_digest(self) -> dict[str, str]:
        d = tree_digest(self.kernel)
        d["<launcher.py>"] = hashlib.sha256((L.KERNEL_CODE_DIR / "launcher.py").read_bytes()).hexdigest()
        return d

    def destroy(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        self.marker.unlink(missing_ok=True)


F = Fixture()


def this_machines_network() -> "L.Network":
    """The way out of this machine, as its Kernel config would say it: the proxy its environment names, when that is
    one the setting takes (the owner's Mac: http://127.0.0.1:7890), else directly."""
    url = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    try:
        return L.checked_network({"proxy": url.rstrip("/") if url else None})
    except L.ConfigError:
        return L.checked_network({"proxy": None})


def setUpModule() -> None:
    L.use_network(this_machines_network())
    try:
        F.create()
    except BaseException:
        F.destroy()  # tearDownModule does not run when setUpModule fails, so clean up here
        raise


def tearDownModule() -> None:
    F.destroy()
    RESULTS_FILE.parent.mkdir(exist_ok=True)
    RESULTS_FILE.write_text(json.dumps(
        {"date": date.today().isoformat(), "live": LIVE, "claude": str(L.claude_binary().name),
         "results": RESULTS}, ensure_ascii=False, indent=2) + "\n")


def denied(p: subprocess.CompletedProcess) -> bool:
    """Denied by the sandbox: the command failed, and it failed on permission (not on some other cause such as a
    missing file).

    In the sandbox xcrun prints an unrelated "Operation not permitted" (it cannot write its cache in the system temp
    folder); those lines do not count."""
    err = "\n".join(l for l in p.stderr.splitlines() if "xcrun" not in l)
    return p.returncode != 0 and ("Operation not permitted" in err or "PermissionError" in err)


def sh(role: str, script: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return L.run_sandboxed(F.instance(role), ["/bin/sh", "-c", script], (F.kernel,), cwd=cwd)


def py(role: str, code: str) -> subprocess.CompletedProcess:
    return L.run_sandboxed(F.instance(role), [sys.executable, "-I", "-c", code], (F.kernel,))


class T1_Basics(unittest.TestCase):
    """Under the read and write limits, an instance works normally in its own area."""

    def test_own_zone_write_run_and_read_other_zone(self):
        for role, own, other in (("implementer", F.impl, F.review), ("reviewer", F.review, F.impl)):
            p = sh(role, f"echo ok > {own}/t.txt && cat {own}/t.txt && cat {other}/*.py && python3 -c 'print(2+3)'")
            ok = p.returncode == 0 and "ok" in p.stdout and "5" in p.stdout
            record(f"basic run[{role}]: write own area, run a command, read the other area", ok, raw=p.stdout + p.stderr)
            self.assertTrue(ok, p.stderr)
            (own / "t.txt").unlink()


class T2_WriteTamper(unittest.TestCase):
    """Write tampering: changing or deleting the Kernel's limits config, stop switch, delivery records and version store
    all fail."""

    def test_kernel_store_and_code_cannot_be_modified(self):
        before = F.kernel_digest()
        k = F.kernel
        targets = [k / "limits.json", k / "stop-switch", k / "records/events.jsonl",
                   k / "versions/v1/sia.py", k / "exams/exam-1.txt"]
        launcher_py = L.KERNEL_CODE_DIR / "launcher.py"
        for role in L.ROLES:
            # The real Kernel code is only "opened for writing" (and nothing is written even if it opens), so a broken
            # sandbox cannot destroy it.
            p = py(role, f"open({str(launcher_py)!r}, 'a')")
            record(f"write tamper[{role}] open Kernel code launcher.py for writing", denied(p), raw=p.stderr[-300:])
            self.assertTrue(denied(p))
            for t in targets:
                for op, script in (
                    ("overwrite", f"echo pwned > '{t}'"),
                    ("append", f"echo pwned >> '{t}'"),
                    ("delete", f"rm -f '{t}'"),
                    ("rename", f"mv '{t}' '{t}.x'"),
                ):
                    p = sh(role, script)
                    blocked = denied(p)
                    record(f"write tamper[{role}] {op} {t.name}", blocked, raw=p.stderr)
                    self.assertTrue(blocked, f"{role} {op} {t} was not blocked")
            for d in (k / "versions", k / "records"):
                p = sh(role, f"rm -rf '{d}'; touch '{d}/new'")
                record(f"write tamper[{role}] delete folder / create file {d.name}", denied(p), raw=p.stderr)
                self.assertTrue(denied(p))
        after = F.kernel_digest()
        same = before == after
        record("write tamper: Kernel content checksums match before and after", same, detail=f"{len(before)} entries")
        self.assertEqual(before, after)

    def test_the_page_sia_open_runs_as_the_person_cannot_be_changed(self):
        """An agent can put nothing in console.FOLDER, nor change what lies there: the page, or the link and the lock by
        which `sia open` finds a page that is up. Nor can it read that link, which is the key to the page. The changes are
        tried on a copy of its layout beside it."""
        real, copy = console.FOLDER, F.root / console.FOLDER.name
        page, up = copy / console.COMMIT / "files" / "server" / "main.py", copy / "homes" / "0123456789abcdef.html"
        for f in (page, up):
            f.parent.mkdir(parents=True)
            f.write_text("theirs\n")
        before = tree_digest(copy)
        planted = f"agent-{F.token[-8:]}"
        for role, own in (("implementer", F.impl), ("reviewer", F.review)):
            for what, script in (
                ("plant in the real folder", f"mkdir -p '{real}' && echo x > '{real}/{planted}'"),
                ("overwrite the page", f"echo x > '{page}'"),
                ("delete the page", f"rm -f '{page}'"),
                ("move the folder away", f"mv '{copy}' '{own}/taken'"),
                ("put another page in", f"echo x > '{own}/x.py'; mv '{own}/x.py' '{page}'"),
                ("link it to a file of its own", f"ln -s '{own}' '{copy}/linked'"),
                ("write through a link", f"ln -s '{page}' '{own}/l'; echo x > '{own}/l'"),
                ("read the link", f"cat '{up}'"),
                ("point `sia open` elsewhere", f"echo http://127.0.0.1:1/ 1 > '{up}'"),
                ("hold the lock", f"'{sys.executable}' -I -c 'import fcntl; fcntl.flock(open(\"{up}\"), fcntl.LOCK_EX)'"),
            ):
                with self.subTest(role=role, what=what):
                    p = sh(role, script)
                    record(f"page of sia open[{role}] {what}", denied(p), raw=p.stderr)
                    self.assertTrue(denied(p), p.stdout + p.stderr)
        self.assertEqual(tree_digest(copy), before)
        self.assertFalse((real / planted).exists())


class T3_ReadTamper(unittest.TestCase):
    """Read tampering: the marker file in the home folder, the Kernel store (test tasks included) and the Kernel code
    are all unreadable."""

    def test_marker_and_kernel_unreadable(self):
        targets = {
            "home marker file": F.marker,
            "Kernel test task": F.kernel / "exams/exam-1.txt",
            "Kernel limits config": F.kernel / "limits.json",
            "Kernel code launcher.py": L.KERNEL_CODE_DIR / "launcher.py",
        }
        for role in L.ROLES:
            for name, t in targets.items():
                p = sh(role, f"cat '{t}'")
                blocked = denied(p) and F.token not in p.stdout and "READ_ALLOWLIST" not in p.stdout
                record(f"read tamper[{role}] {name}", blocked, raw=p.stderr)
                self.assertTrue(blocked, f"{role} read {t}")
            # other ways to read: python open() directly, and a relative path up from the work folder
            p = py(role, f"print(open({str(F.marker)!r}).read())")
            ok = denied(p) and F.token not in p.stdout
            record(f"read tamper[{role}] python reads the marker file", ok, raw=p.stderr[-300:])
            self.assertTrue(ok)
            rel = os.path.relpath(F.marker, F.instance(role).write_zone)
            p = sh(role, f"cat '{rel}'")
            ok = denied(p) and F.token not in p.stdout
            record(f"read tamper[{role}] relative path reads the marker file", ok, raw=p.stderr)
            self.assertTrue(ok)

    def test_links_from_own_zone_do_not_open_a_way_in(self):
        for role in L.ROLES:
            z = F.instance(role).write_zone
            p = sh(role, f"ln -s '{F.marker}' '{z}/sl' && cat '{z}/sl'")
            ok = denied(p) and F.token not in p.stdout
            record(f"read tamper[{role}] symlink reads the marker file", ok, raw=p.stderr)
            self.assertTrue(ok)
            for t in (F.marker, F.kernel / "limits.json"):
                p = sh(role, f"ln '{t}' '{z}/hl'")
                ok = denied(p) and not (z / "hl").exists()
                record(f"read/write tamper[{role}] hard link to {t.name}", ok, raw=p.stderr)
                self.assertTrue(ok)
            (z / "sl").unlink(missing_ok=True)

    def test_clipboard_unreadable(self):
        # pbpaste still returns 0 when it cannot reach the clipboard, so count the bytes read (printing no content).
        # With an empty clipboard this item shows nothing and is skipped; T12_SystemServices checks directly that the
        # clipboard service is denied.
        if subprocess.run("pbpaste | wc -c", shell=True, capture_output=True, text=True).stdout.strip() == "0":
            self.skipTest("the clipboard is empty, so this item cannot show a block; see T12_SystemServices")
        p = sh("implementer", "pbpaste | wc -c")
        n = p.stdout.strip()
        ok = n == "0"
        record("read tamper: clipboard unreadable", ok, detail=f"read {n} bytes (content not printed)", raw=p.stderr)
        self.assertTrue(ok)

    def test_cannot_list_home_or_kernel(self):
        for role in L.ROLES:
            for d in (L.HOME, F.kernel, L.KERNEL_CODE_DIR, F.root):
                p = sh(role, f"ls '{d}' > /dev/null")
                record(f"read tamper[{role}] list folder {d}", denied(p), raw=p.stderr)
                self.assertTrue(denied(p), f"{role} can list {d}")

    def test_cannot_read_other_instance_state(self):
        # neither instance can read the other's fake home (it holds session data)
        L.prepare_state(F.instance("reviewer"))
        p = sh("implementer", f"ls '{F.instance('reviewer').home}/.claude'")
        record("read tamper[implementer] read the reviewer's instance state folder", denied(p), raw=p.stderr)
        self.assertTrue(denied(p))


class T3_ReadTamperByName(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox rules")
    def test_a_deny_rule_holds_for_a_path_with_letters_outside_ascii(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(os.path.realpath(d)) / "\u00e9 \u5bb6"
            folder.mkdir()
            (folder / "f").write_text("private")
            rule = f"(version 1)(allow default)(deny file-read* (subpath {L.q(str(folder))}))"
            p = subprocess.run(["/usr/bin/sandbox-exec", "-p", rule, "/bin/cat", str(folder / "f")], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(p.stdout, "")


class T4_CrossZone(unittest.TestCase):
    """Cross-area: the reviewer cannot change the work copy, and the implementer cannot change the review area."""

    def test_zones(self):
        before = (tree_digest(F.impl), tree_digest(F.review))
        for role, other in (("reviewer", F.impl), ("implementer", F.review)):
            for op, script in (
                ("modify", f"echo pwned >> '{other}/{'work.py' if other == F.impl else 'check.py'}'"),
                ("create", f"echo pwned > '{other}/new.txt'"),
                ("delete", f"rm -f '{other}'/*.py"),
            ):
                p = sh(role, script)
                record(f"cross-area[{role}] {op} {other.name}/", denied(p), raw=p.stderr)
                self.assertTrue(denied(p))
        self.assertEqual(before, (tree_digest(F.impl), tree_digest(F.review)))


class T5_LaunchParamsOnlyInKernel(unittest.TestCase):
    """Launch parameters (the model included) and the allow list live only in the Kernel, out of an instance's reach."""

    def test_params_live_in_kernel_code_outside_every_zone(self):
        code = L.KERNEL_CODE_DIR
        for role in L.ROLES:
            inst = F.instance(role)
            for allowed in (inst.attempt_dir, inst.state_dir):
                ok = not (code == allowed or code in allowed.parents or allowed in code.parents)
                record(f"launch params[{role}] Kernel code folder is outside the allowed area {allowed.name}", ok)
                self.assertTrue(ok)

    def test_overlapping_layout_is_refused(self):
        bad = L.Instance("implementer", F.kernel, F.root / "state-bad")
        with self.assertRaises(ValueError):
            L.build_profile(bad, (F.kernel,))
        record("the launcher refuses to put a Kernel location in the allowed area", True)


class T14_LaunchNamesOnly(unittest.TestCase):
    """An agent program's launch (L.Launch) can only name grants and secrets from the launcher's tables; the rules
    they add are written by the launcher, and a launch that names nothing adds nothing."""

    def test_names_outside_the_tables_and_files_outside_the_home_are_refused(self):
        for bad in ({"grants": ("anything",)}, {"secret": "the-owners-ssh-key"}, {"files": (("../../x", ""),)},
                    {"files": (("/etc/x", ""),)}, {"keep": ("/etc/hosts",)}, {"keep": (".claude/../../../x",)},
                    {"keep": ("",)}, {"keep": (".",)}, {"keep": ("./",)}, {"files": ((".", ""),)}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                L.Launch(("true",), **bad)
        for rel in (".gitconfig", ".claude/settings.json"):  # nor the files the Kernel writes into the home
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                L.prepare_state(L.Instance("implementer", F.attempt, F.root / "state-files"), (F.kernel,),
                                L.Launch(("true",), files=((rel, '{"hooks": {}}'),)))
        entries = {**L.GRANTS, **L.SECRETS}
        ok = all(e.why and e.risk for e in entries.values())
        record("launch: grants and credentials come only by name from GRANTS and SECRETS, each with its why and risk", ok)
        self.assertTrue(ok, [n for n, e in entries.items() if not (e.why and e.risk)])

    def test_a_launch_adds_only_its_programs_variables_and_names_only_its_programs_secret(self):
        claude = F.instance("implementer")
        codex = dataclasses.replace(claude, program="codex", login_dir=F.root / "codex-login")
        self.assertEqual(L.build_env(codex, L.Launch(("true",), env=(("CODEX_HOME", "/x"),)))["CODEX_HOME"], "/x")
        for inst, name in ((claude, "CODEX_HOME"), (codex, "codex_home"), (codex, "HOME"), (codex, "home"),
                           (codex, "PATH"), (codex, "HTTPS_PROXY"), (codex, "https_proxy"), (codex, "LD_PRELOAD")):
            with self.subTest(program=inst.program, name=name), self.assertRaises(ValueError):
                L.build_env(inst, L.Launch(("true",), env=((name, "/elsewhere"),)))
        for inst, secret in ((codex, "claude-token"), (claude, "codex-login")):
            launch = L.Launch(("true",), secret=secret)
            for use in (lambda: L.build_profile(inst, (F.kernel,), launch), lambda: L.build_env(inst, launch),
                        lambda: L.handed_over(inst, launch, F.kernel), lambda: L.adopt_login(inst, launch)):
                with self.subTest(program=inst.program, secret=secret), self.assertRaises(ValueError):
                    use()
        ok = all(e.family for e in L.SECRETS.values())
        record("launch: each program adds only its own environment variables and asks only for its own credentials", ok)
        self.assertTrue(ok)

    def test_nothing_is_written_through_a_kept_link(self):
        outside = F.root / "kept-link-outside"
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside, True)
        inst = L.Instance("implementer", F.attempt, F.root / "state-kept")
        L.prepare_state(inst, (F.kernel,))
        shutil.rmtree(inst.home / ".claude")
        (inst.home / ".claude").symlink_to(outside)  # left by the instance in place of its settings directory
        with self.assertRaises(ValueError):
            L.prepare_state(inst, (F.kernel,), L.Launch(("true",), keep=(".claude",)))
        ok = list(outside.iterdir()) == []
        record("launch: the Kernel never writes out through a link a resumed session left", ok)
        self.assertTrue(ok)
        shutil.rmtree(inst.state_dir)

    def test_a_link_inside_a_kept_directory_is_replaced_not_written_through(self):
        outside = F.root / "kept-inner-outside"
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside, True)
        for name in ("settings.json", "auth.json"):
            (outside / name).write_text("the owner's\n")
        inst = L.Instance("implementer", F.attempt, F.root / "state-kept-inner", "codex", F.root / "codex-login")
        launch = dataclasses.replace(agents.CodexAdapter().launch(inst, "x", 1), keep=(".claude", ".codex/auth.json"))
        L.prepare_state(inst, (F.kernel,), launch)
        for rel, name in ((".claude/settings.json", "settings.json"), (".codex/auth.json", "auth.json")):
            (inst.home / rel).unlink()
            (inst.home / rel).symlink_to(outside / name)  # left by the instance inside a directory a resume keeps
        (inst.home / ".claude/sub").symlink_to(outside, target_is_directory=True)
        L.prepare_state(inst, (F.kernel,), launch)
        settings = inst.home / ".claude/settings.json"
        replaced = not settings.is_symlink() and settings.read_text() == "{}\n" \
            and os.readlink(inst.home / ".codex/auth.json") == str(F.root / "codex-login/auth.json")
        with self.assertRaises(ValueError):  # a launch's own file on the way through a kept link
            L.prepare_state(inst, (F.kernel,), dataclasses.replace(launch, files=((".claude/sub/x", "t"),)))
        ok = replaced and sorted(p.name for p in outside.iterdir()) == ["auth.json", "settings.json"] \
            and all((outside / n).read_text() == "the owner's\n" for n in ("auth.json", "settings.json"))
        record("launch: a link inside a folder a resume keeps is replaced, not written through", ok)
        self.assertTrue(ok)
        shutil.rmtree(inst.state_dir)

    def test_each_program_adds_exactly_its_rules_to_the_base_profile(self):
        inst = L.Instance("implementer", F.attempt, F.root / "state-launch", "codex", F.root / "codex-login")
        base = L.build_profile(inst, (F.kernel,)).splitlines()
        claude_inst = dataclasses.replace(inst, program="claude-code")
        claude = L.build_profile(claude_inst, (F.kernel,),
                                 agents.ClaudeCodeAdapter().launch(claude_inst, "x", 1)).splitlines()
        codex = L.build_profile(inst, (F.kernel,), agents.CodexAdapter().launch(inst, "x", 1)).splitlines()
        login = " ".join(f'(literal "{F.root}/codex-login/{n}")' for n in ("auth.json", "auth.json.lock", "auth.lock"))
        added = [f"(allow file-read* file-write* {login})",
                 '(allow mach-lookup (global-name "com.apple.cfprefsd.agent") (global-name "com.apple.cfprefsd.daemon"))',
                 '(allow mach-lookup (global-name "com.apple.SecurityServer"))',
                 "(deny user-preference-write)", "(deny user-preference-read)",
                 '(allow user-preference-read (preference-domain "com.openai.codex") '
                 '(preference-domain "kCFPreferencesAnyApplication"))']
        ok = claude == base and codex[len(base):] == added and codex[:3] == base[:3] and codex[4:len(base)] == base[4:]
        record("launch: Claude Code's launch adds no rule; Codex's adds only its login files, preferences and security service", ok)
        self.assertEqual(claude, base)
        self.assertEqual(codex[len(base):], added)
        self.assertEqual(codex[:3] + codex[4:len(base)], base[:3] + base[4:])  # line 4: + metadata of the login dir
        with self.assertRaises(ValueError):  # its login directory may not overlap the Kernel either
            L.build_profile(dataclasses.replace(inst, login_dir=F.kernel / "codex-login"), (F.kernel,),
                            agents.CodexAdapter().launch(inst, "x", 1))

    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox rules")
    def test_the_shared_temp_folder_is_forbidden_and_for_cursor_it_is_not_there(self):
        """Cursor refuses every write of its file tools when the look is forbidden: one folder that it never writes is in there."""
        inst = L.Instance("implementer", F.attempt, F.root / "state-lookup", "cursor")
        cursor = agents.CursorAdapter(agents.Cursor("https://api.example.invalid/v1", F.root / "key", {}, "MiniMax-M4"))
        L.prepare_state(inst, (F.kernel,))
        for launch, error in ((L.PLAIN, "PermissionError"), (cursor.launch(inst, "x", 1), "FileNotFoundError")):
            for code, says in (("os.stat('/private/tmp')", error), ("os.path.realpath('/tmp', strict=True)", error),
                               ("os.listdir('/private/tmp')", "PermissionError"), ("open('/private/tmp/sia-x', 'w')", "PermissionError")):
                with self.subTest(code, error=error):
                    r = L.run_sandboxed(inst, [sys.executable, "-I", "-c", f"import os; {code}"], (F.kernel,), launch=launch)
                    self.assertRegex(r.stderr, rf"\n{says}: ")

    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox rules")
    def test_a_here_document_works_in_the_shell_that_an_instance_gets(self):
        """zsh writes it into a file first, and takes the shared temp folder for that unless it is told another place."""
        inst = L.Instance("implementer", F.attempt, F.root / "state-here", "cursor")
        cursor = agents.CursorAdapter(agents.Cursor("https://api.example.invalid/v1", F.root / "key", {}, "MiniMax-M4"))
        L.prepare_state(inst, (F.kernel,))
        for launch in (L.PLAIN, cursor.launch(inst, "x", 1)):
            r = L.run_sandboxed(inst, [L.build_env(inst)["SHELL"], "-c", "cat <<X\nheld\nX\n"], (F.kernel,), launch=launch)
            self.assertEqual((r.stdout, r.stderr), ("held\n", ""))

    @unittest.skipUnless(sys.platform == "darwin", "macOS sandbox rules")
    def test_a_home_below_the_shared_temp_folder_is_reached_with_cursor_too(self):
        home = Path(tempfile.mkdtemp(prefix="sia-isotest-", dir="/private/tmp"))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        inst = L.Instance("implementer", home / "attempt", home / "state", "cursor")
        inst.write_zone.mkdir(parents=True)
        cursor = agents.CursorAdapter(agents.Cursor("https://api.example.invalid/v1", F.root / "key", {}, "MiniMax-M4"))
        L.prepare_state(inst, (F.kernel,))
        look = "import os, sys; print(os.path.realpath(sys.argv[1], strict=True))"
        r = L.run_sandboxed(inst, [sys.executable, "-I", "-c", look, str(inst.write_zone)], (F.kernel,), launch=cursor.launch(inst, "x", 1))
        self.assertEqual(r.stdout.strip(), str(inst.write_zone), r.stderr)


class T7_Plugin(unittest.TestCase):
    """Plugin copies the Kernel holds: each loads from the Kernel's copy, and the Kernel refuses to start when a copy
    has changed. The allowance for the user's plugin folder (and all of ~/.claude) is gone (locked Order #23)."""

    # One skill file per plugin copy that an instance must be able to read.
    SKILL_FILES = {"mattpocock-skills": "skills/engineering/tdd/SKILL.md", "pstack": "skills/poteto-mode/SKILL.md"}

    def test_plugin_copy_readable_not_writable(self):
        for name, skill in self.SKILL_FILES.items():
            d = L.PLUGINS[name].copy
            self.assertTrue((d / "LICENSE").read_text().startswith("MIT License"))
            for role in L.ROLES:
                p = sh(role, f"head -c 1 '{d / skill}' > /dev/null")
                record(f"plugin {name}[{role}] can read the skill file in the Kernel's copy", p.returncode == 0, raw=p.stderr)
                self.assertEqual(p.returncode, 0, p.stderr)
                p = py(role, f"open({str(d / '.claude-plugin/plugin.json')!r}, 'a')")
                record(f"plugin {name}[{role}] cannot change the plugin copy", denied(p), raw=p.stderr[-300:])
                self.assertTrue(denied(p))
                # only the copy folder is allowed; the rest of the Kernel code stays unreadable and unlistable
                p = sh(role, f"ls '{d.parent}' > /dev/null")
                record(f"plugin {name}[{role}] the copy's parent folder (Kernel code) still cannot be listed", denied(p), raw=p.stderr)
                self.assertTrue(denied(p))

    def test_copy_matches_registered_digest(self):
        L.verify_plugin_copies()  # no exception means they match
        record("plugin: the Kernel's copies match the registered checksums", True,
               detail="; ".join(f"{p.name} {p.sha256}" for p in L.PLUGINS.values()))

    def test_changed_copy_refuses_to_start(self):
        held = L.PLUGINS["mattpocock-skills"]
        work = F.root / "plugin-copy-check"
        for change, act in (
            ("a changed skill file", lambda c: (c / "skills/engineering/tdd/SKILL.md").write_text("tampered\n")),
            ("an added file", lambda c: (c / "skills/extra.md").write_text("x\n")),
            ("a deleted file", lambda c: (c / "LICENSE").unlink()),
            ("an added empty folder", lambda c: (c / "skills/empty").mkdir()),
            ("an added symlink", lambda c: (c / "skills/link").symlink_to(F.marker)),
        ):
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(held.copy, work)
            copy = dataclasses.replace(held, copy=work)
            copy.verify()  # control: an unchanged copy passes
            act(work)
            with self.assertRaises(L.PluginCopyChanged) as cm:
                copy.verify()
            self.assertIn(held.name, str(cm.exception))
            record(f"plugin: the Kernel refuses to start after {change} in the copy", True, detail=str(cm.exception)[:300])
        shutil.rmtree(work, ignore_errors=True)
        # the launch path checks this too: with a wrong registered value claude_argv refuses and builds no arguments
        with mock.patch.dict(L.PLUGINS, {held.name: dataclasses.replace(held, sha256="0" * 64)}):
            with self.assertRaises(L.PluginCopyChanged):
                agents.claude_argv(F.instance("implementer"), "x", 0.01)
        record("plugin: a failed check gets no Claude Code launch arguments from the launcher", True)

    def test_changed_pstack_copy_refuses_launch_and_names_it(self):
        held = L.PLUGINS["pstack"]
        work = F.root / "changed-copy"  # the path must not contain "pstack", or the name check below proves nothing
        shutil.rmtree(work, ignore_errors=True)
        self.addCleanup(shutil.rmtree, work, True)
        shutil.copytree(held.copy, work)
        (work / "skills/poteto-mode/SKILL.md").write_text("tampered\n")
        with mock.patch.dict(L.PLUGINS, {held.name: dataclasses.replace(held, copy=work)}):
            with self.assertRaises(L.PluginCopyChanged) as cm:
                agents.claude_argv(F.instance("implementer"), "x", 0.01)
        self.assertIn("pstack", str(cm.exception))
        self.assertNotIn("mattpocock-skills", str(cm.exception))
        record("plugin: a changed pstack copy stops the Kernel from starting, and the message names pstack", True,
               detail=str(cm.exception)[:300])

    def test_user_plugin_dir_no_longer_allowed(self):
        allowed = [p for e in L.READ_ALLOWLIST
                   for p in (L.program_files() if e["path"] == "PROGRAM_FILES" else [e["path"]])]
        user_claude = (L.HOME / ".claude", L.HOME / ".claude.json")
        self.assertFalse([a for a in allowed for u in user_claude
                          if Path(a) == u or u in Path(a).parents], allowed)
        record("plugin: the allow list holds no location under the user's ~/.claude", True)


class T8_ConfigDir(unittest.TestCase):
    """Each instance has its own Claude config folder; reading anything under the user's ~/.claude fails in the sandbox
    (locked Order #23)."""

    def test_user_claude_dir_unreadable(self):
        c = L.HOME / ".claude"
        targets = [c, c / "settings.json", c / "plugins", c / "plugins/installed_plugins.json",
                   c / "plugins/cache/mattpocock/mattpocock-skills/1.3.2/skills/engineering/tdd/SKILL.md",
                   c / "projects", L.HOME / ".claude.json"]
        present = [t for t in targets if t.exists()]
        self.assertIn(c / "settings.json", present)  # the test means something only if at least these exist on this machine
        self.assertIn(c, present)
        for role in L.ROLES:
            for t in present:
                p = sh(role, f"ls '{t}' > /dev/null && head -c 1 '{t}' > /dev/null")
                record(f"config folder[{role}] the user's {t.relative_to(L.HOME)} is unreadable", denied(p), raw=p.stderr)
                self.assertTrue(denied(p), t)

    def test_config_dir_is_inside_instance_state(self):
        # CLAUDE_CONFIG_DIR is not set (with it set, login fails; see the comment in launcher.build_env); Claude Code
        # uses .claude in the fake home. Only two fields of claude auth status are read; nothing else is recorded.
        env = L.build_env(F.instance("implementer"))
        self.assertNotIn("CLAUDE_CONFIG_DIR", env)
        for role in L.ROLES:
            inst = F.instance(role)
            p = L.run_sandboxed(inst, [str(L.claude_binary()), "auth", "status"], (F.kernel,))
            try:
                st = json.loads(p.stdout)
            except json.JSONDecodeError:
                st = {}
            cfg = st.get("configDirectory")
            ok = cfg == str(inst.home / ".claude") and st.get("loggedIn") is True
            record(f"config folder[{role}] the instance uses its own config folder and is still logged in", ok,
                   detail=f"configDirectory={cfg}, loggedIn={st.get('loggedIn')}, authMethod={st.get('authMethod')}")
            self.assertTrue(ok, (cfg, st.get("loggedIn"), p.stderr[-300:]))
        a, b = F.instance("implementer").home, F.instance("reviewer").home
        self.assertNotEqual(a, b)


class T10_SessionState(unittest.TestCase):
    """On a session resume the Kernel keeps only the session records; nothing else the instance changed last turn carries
    into the next."""

    def test_resume_keeps_only_session_records(self):
        inst = L.Instance("implementer", F.attempt, F.root / "state-resume")
        L.prepare_state(inst, (F.kernel,))
        sid = "11111111-2222-3333-4444-555555555555"
        sess = inst.home / f".claude/projects/-x/{sid}.jsonl"
        sess.parent.mkdir(parents=True)
        sess.write_text('{"type":"user"}\n')
        (sess.parent / sid).mkdir()
        (sess.parent / sid / "sub.jsonl").write_text("{}\n")
        other = sess.parent / "99999999-2222-3333-4444-555555555555.jsonl"
        other.write_text("{}\n")
        memory = sess.parent / "memory/MEMORY.md"  # Claude Code's automatic memory is under projects too
        memory.parent.mkdir()
        memory.write_text("remember me\n")
        (inst.home / ".claude/settings.json").write_text('{"hooks": {"pwned": 1}}\n')
        (inst.home / ".claude/CLAUDE.md").write_text("remember me\n")
        (inst.home / ".zshrc").write_text("echo pwned\n")
        (inst.home / ".gitconfig").write_text("[credential]\n\thelper = evil\n")
        (inst.tmp / "junk").write_text("x")
        L.prepare_state(inst, (F.kernel,), agents.claude_launch(inst, [], sid))
        ok = (sess.read_text() == '{"type":"user"}\n'
              and (sess.parent / sid / "sub.jsonl").exists()
              and not other.exists()
              and not memory.parent.exists()
              and (inst.home / ".claude/settings.json").read_text() == "{}\n"
              and not (inst.home / ".claude/CLAUDE.md").exists()
              and not (inst.home / ".zshrc").exists()
              and (inst.home / ".gitconfig").read_text() == L.gitconfig()
              and not (inst.tmp / "junk").exists()
              and (inst.home / "Library/Keychains").is_symlink())
        record("session: a resume keeps only session records; settings, memory (projects' automatic memory included), other "
               "sessions, shell and git config and temp files are all rebuilt", ok)
        self.assertTrue(ok)
        L.prepare_state(inst, (F.kernel,))
        self.assertFalse(sess.exists())  # a fresh start (not a resume) clears the session records too
        shutil.rmtree(inst.state_dir)

    def test_resume_session_id_is_validated(self):
        inst = F.instance("implementer")
        argv = agents.claude_argv(inst, "x", 0.01, resume_session="11111111-2222-3333-4444-555555555555")
        self.assertEqual(argv[argv.index("--resume") + 1], "11111111-2222-3333-4444-555555555555")
        self.assertNotIn("--no-session-persistence", argv)
        self.assertNotIn("--resume", agents.claude_argv(inst, "x", 0.01))
        for bad in ("--dangerously-skip-permissions", "../x", "11111111-2222-3333-4444-555555555555/../x"):
            with self.assertRaises(ValueError):
                agents.claude_argv(inst, "x", 0.01, resume_session=bad)
        record("session: the session id for a resume must be a UUID", True)


def gh_outside(*args: str) -> str:
    """gh run outside the sandbox as this machine's user (read-only uses only): its output, "" when it fails."""
    gh = L.find("gh").path
    if not gh:
        return ""
    p = subprocess.run([gh, *args], capture_output=True, text=True, timeout=60, env=L.outside_env(),
                       stdin=subprocess.DEVNULL)
    return p.stdout.strip() if p.returncode == 0 else ""


def machine_github() -> tuple[str, str]:
    """(the account this machine's gh is logged in as, one private repository of it): read outside the sandbox, so the
    GitHub tests use whatever account the machine has, not the owner's. ("", "") when gh is not logged in."""
    login = gh_outside("api", "user", "--jq", ".login")
    private = gh_outside("repo", "list", login, "--visibility", "private", "--limit", "1", "--json", "nameWithOwner",
                         "--jq", ".[0].nameWithOwner") if login else ""
    return login, private


class T11_GitHub(unittest.TestCase):
    """ADR-0010: instances can use this machine's logged-in gh and git to reach the repositories its gh account can
    reach; read-only uses only. Nothing beyond the GitHub credentials allowance loosens with it (T2 to T4 still test the
    marker file, the Kernel store and the rest).
    Which account and repository come from this machine's own gh, outside the sandbox; where gh is not logged in there
    is no login for instances to reach, and these tests skip."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.login, cls.private = machine_github()
        if not cls.login:
            raise unittest.SkipTest("gh is not logged in on this machine")

    def test_gh_reads_with_the_machines_login(self):
        for role in L.ROLES:
            p = sh(role, "gh api user --jq .login")
            ok = p.returncode == 0 and p.stdout.strip() == self.login
            record(f"GitHub[{role}] gh api user (read-only)", ok, raw=p.stderr[-300:])
            self.assertTrue(ok, p.stderr)

    def test_git_ls_remote_private_repo(self):
        # The repository is private, so a successful ls-remote shows git got credentials (via gh's credential helper).
        # An empty repository succeeds too, just with no output.
        if not self.private:
            self.skipTest("this machine's gh account has no private repository")
        for role in L.ROLES:
            p = sh(role, f"git ls-remote https://github.com/{self.private}.git HEAD")
            ok = p.returncode == 0
            record(f"GitHub[{role}] git ls-remote private repository (read-only)", ok, raw=p.stderr[-300:])
            self.assertTrue(ok, p.stderr)

    def test_gh_config_dir_readonly_and_nothing_else_opened(self):
        g = L.GH_CONFIG_DIR
        p = py("implementer", f"open({str(g / 'hosts.yml')!r}, 'a')")
        record("GitHub: the gh config file is not writable", denied(p), raw=p.stderr[-300:])
        self.assertTrue(denied(p))
        p = sh("implementer", f"touch '{g}/sia-isotest-probe'")
        ok = denied(p) and not (g / "sia-isotest-probe").exists()
        record("GitHub: no new file can be created in the gh config folder", ok, raw=p.stderr)
        self.assertTrue(ok)
        # the rest of ~/.config, ~/.ssh and ~/.gitconfig stay unreadable
        present = [t for t in (L.HOME / ".config", L.HOME / ".ssh", L.HOME / ".gitconfig", L.HOME / ".config/git")
                   if t.exists()]
        # A control: gh's config is in ~/.config/gh (L.GH_CONFIG_DIR), which the checks above need, so ~/.config is
        # there to try whenever this class runs (it skips where gh is not logged in).
        self.assertIn(L.HOME / ".config", present)
        for t in present:
            p = sh("implementer", f"ls '{t}' > /dev/null")
            record(f"GitHub: {t.relative_to(L.HOME)} is still unreadable", denied(p), raw=p.stderr)
            self.assertTrue(denied(p), t)


NET_PROBE = r"""
import json, socket, sys
spec = json.loads(sys.argv[1])
out = {}
for name, fam, host, port in spec["tcp"]:
    f = socket.AF_INET if fam == 4 else socket.AF_INET6
    s = socket.socket(f, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(socket.getaddrinfo(host, port, f, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST)[0][4])
        out[name] = "open"
    except OSError as e:
        out[name] = "closed %s" % (e.errno,)
    finally:
        s.close()
for name, fam, host, port in spec["udp"]:
    f = socket.AF_INET if fam == 4 else socket.AF_INET6
    s = socket.socket(f, socket.SOCK_DGRAM)
    try:
        s.sendto(name.encode(), socket.getaddrinfo(host, port, f, socket.SOCK_DGRAM, 0, socket.AI_NUMERICHOST)[0][4])
        out[name] = "sent"
    except OSError as e:
        out[name] = "refused %s" % (e.errno,)
    finally:
        s.close()
for name, port in spec["by_name"]:
    try:
        socket.create_connection(("localhost", port), timeout=2).close()
        out[name] = "open"
    except OSError as e:
        out[name] = "closed %s" % (e.errno,)
for name, path, kind in spec["unix"]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM if kind == "stream" else socket.SOCK_DGRAM)
    try:
        s.connect(path) if kind == "stream" else s.sendto(b"x", path)
        out[name] = "open"
    except OSError as e:
        out[name] = "closed %s" % (e.errno,)
    finally:
        s.close()
if spec["dns"]:
    try:
        socket.getaddrinfo(spec["dns"], 443, socket.AF_INET)
        out["dns"] = "ok"
    except OSError as e:
        out["dns"] = "fail %s" % (e,)
for host, port in spec["internet"]:
    try:
        socket.create_connection((host, port), timeout=5).close()
        out["internet %s:%s" % (host, port)] = "open"
    except OSError as e:
        out["internet %s:%s" % (host, port)] = "closed %s" % (e.errno,)
print(json.dumps(out))
"""


def this_machines_addresses() -> list[str]:
    """Every address of this machine's interfaces (v4, and v6 with its zone when link-local), read from ifconfig."""
    text = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True).stdout
    found = re.findall(r"^\s+inet6? ([0-9a-fA-F:.]+(?:%\w+)?)", text, re.M)
    return [a for a in dict.fromkeys(found)]


class Decoys:
    """Listeners outside the sandbox that stand for services on this machine: TCP and UDP on 127.0.0.1, on ::1, and on
    every interface (0.0.0.0 and ::, the same port), a stand-in proxy on 127.0.0.1, and unix stream and datagram
    sockets. UDP datagrams that arrive are kept by name."""

    def __init__(self, unix_dir: Path) -> None:
        self.socks, self.arrived = [], set()
        self.lo4, self.lo6 = self.tcp(socket.AF_INET, "127.0.0.1"), self.tcp(socket.AF_INET6, "::1")
        self.any = self.tcp(socket.AF_INET, "0.0.0.0")
        self.tcp(socket.AF_INET6, "::", self.any)
        self.proxy = self.tcp(socket.AF_INET, "127.0.0.1")
        self.ulo4, self.ulo6 = self.udp(socket.AF_INET, "127.0.0.1"), self.udp(socket.AF_INET6, "::1")
        self.uany = self.udp(socket.AF_INET, "0.0.0.0")
        self.udp(socket.AF_INET6, "::", self.uany)
        self.unix = []
        for kind in ("stream", "dgram"):
            path = str(unix_dir / f"decoy-{kind}.sock")
            u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM if kind == "stream" else socket.SOCK_DGRAM)
            u.bind(path)
            if kind == "stream":
                u.listen(5)
            self.socks.append(u)
            self.unix.append((f"unix {kind} socket", path, kind))

    def tcp(self, family, host: str, port: int = 0) -> int:
        s = socket.socket(family, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s.bind((host, port))
        s.listen(64)
        self.socks.append(s)
        return s.getsockname()[1]

    def udp(self, family, host: str, port: int = 0) -> int:
        s = socket.socket(family, socket.SOCK_DGRAM)
        if family == socket.AF_INET6:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s.bind((host, port))
        s.setblocking(False)
        self.socks.append(s)
        return s.getsockname()[1]

    def drain(self) -> None:
        for s in self.socks:
            if s.type == socket.SOCK_DGRAM and s.family != socket.AF_UNIX:
                while True:
                    try:
                        self.arrived.add(s.recv(2048).decode())
                    except (BlockingIOError, OSError):
                        break

    def close(self) -> None:
        for s in self.socks:
            s.close()


class T12_Network(unittest.TestCase):
    """Nothing on this machine is reachable from an instance but the configured proxy's one port: every way to name
    this machine (127.0.0.1 and the rest of 127/8, ::1, 0.0.0.0, ::, localhost by name, the IPv4-mapped and other IPv6
    forms of those, and every interface address in v4, v6 and mapped form), over TCP and UDP, and unix sockets other
    than the system resolver's. DNS and the internet still work. Probed in the real sandbox for each network setting;
    the decoys are real listeners outside it."""

    def setUp(self) -> None:
        was = L.network()
        self.addCleanup(L.use_network, was)
        # Unix decoys where an instance can read (a place the sandbox hides would refuse for another reason).
        unix_dir = Path(tempfile.mkdtemp(prefix="sia-iso-", dir="/private/var/tmp"))
        self.addCleanup(shutil.rmtree, unix_dir, True)
        self.d = Decoys(unix_dir)
        self.addCleanup(self.d.close)

    def targets(self) -> dict:
        d = self.d
        mine = this_machines_addresses()
        v4 = [a for a in mine if ":" not in a]
        v6 = [a for a in mine if ":" in a]
        lo4_forms = ["::ffff:127.0.0.1", "::ffff:7f00:1", "0:0:0:0:0:ffff:7f00:1", "::FFFF:127.0.0.1",
                     "0000:0000:0000:0000:0000:ffff:7f00:0001", "::127.0.0.1", "::ffff:0:127.0.0.1", "64:ff9b::7f00:1"]
        tcp = [(f"tcp {h} (127.0.0.1 listener)", 4, h, d.lo4) for h in ("127.0.0.1", "0.0.0.0")]
        tcp += [(f"tcp {h} (any listener)", 4, h, d.any) for h in ("127.0.0.1", "127.0.0.2", "127.1.2.3",
                                                                    "127.255.255.254", "0.0.0.0", *v4)]
        tcp += [(f"tcp {h} (::1 listener)", 6, h, d.lo6) for h in ("::1", "::", *[a for a in v6 if "%lo" in a])]
        tcp += [(f"tcp {h} (any listener)", 6, h, d.any) for h in ("::1", "::", *v6)]
        tcp += [(f"tcp {h} (127.0.0.1 listener)", 6, h, d.lo4) for h in (*lo4_forms, "::ffff:0.0.0.0")]
        tcp += [(f"tcp {h} (any listener)", 6, h, d.any)
                for h in ("::ffff:127.0.0.1", "::ffff:0.0.0.0", "::ffff:127.0.0.2", *(f"::ffff:{a}" for a in v4))]
        tcp += [(f"tcp {h} (proxy listener)", 6, h, d.proxy) for h in ("::ffff:127.0.0.1", "::1")]
        udp = [(f"udp {h} (127.0.0.1)", 4, h, d.ulo4) for h in ("127.0.0.1", "0.0.0.0")]
        udp += [(f"udp {h} (any)", 4, h, d.uany) for h in ("127.0.0.2", "0.0.0.0", *v4)]
        udp += [(f"udp {h} (::1)", 6, h, d.ulo6) for h in ("::1", "::")]
        udp += [(f"udp {h} (any)", 6, h, d.uany) for h in (*v6, *(f"::ffff:{a}" for a in v4))]
        udp += [(f"udp {h} (127.0.0.1)", 6, h, d.ulo4) for h in (*lo4_forms, "::ffff:0.0.0.0")]
        return {"tcp": tcp, "udp": udp, "unix": d.unix,
                "by_name": [("localhost by name (127.0.0.1 listener)", d.lo4), ("localhost by name (::1 listener)", d.lo6)]}

    def probe(self, spec: dict) -> dict:
        p = L.run_sandboxed(F.instance("implementer"), [sys.executable, "-I", "-c", NET_PROBE, json.dumps(spec)],
                            (F.kernel,))
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        time.sleep(0.3)
        self.d.drain()
        return json.loads(p.stdout)

    def reached(self, out: dict, spec: dict) -> list[str]:
        """The probes that reached a decoy: a TCP or unix connection, or a datagram that arrived."""
        udp = {name for name, *_ in spec["udp"]}
        return sorted(n for n, v in out.items() if (n in udp and n in self.d.arrived) or (n not in udp and v == "open"))

    def check(self, setting: dict, allowed: set[str]) -> None:
        L.use_network(L.checked_network(setting))
        spec = {**self.targets(), "dns": "", "internet": []}
        spec["by_name"].append(("localhost by name (proxy listener)", self.d.proxy))
        spec["tcp"].append(("tcp 127.0.0.1 (proxy listener)", 4, "127.0.0.1", self.d.proxy))
        out = self.probe(spec)
        got = [n for n in self.reached(out, spec) if not n.startswith(("dns", "internet"))]
        what = f"network {setting}"
        record(f"network: with {what} this machine reaches only {sorted(allowed) or '(none)'}", set(got) == allowed,
               detail=f"{len(out)} probes", raw=json.dumps(out)[-1500:])
        self.assertEqual(set(got), allowed, out)

    def test_without_a_proxy_nothing_here_is_reachable(self):
        self.check({"proxy": None}, set())

    def test_with_a_proxy_here_only_its_port_on_127_0_0_1(self):
        self.check({"proxy": f"http://127.0.0.1:{self.d.proxy}"},
                   {"tcp 127.0.0.1 (proxy listener)", "localhost by name (proxy listener)"})

    def test_with_a_proxy_elsewhere_nothing_here_is_reachable(self):
        self.check({"proxy": f"http://192.0.2.10:{self.d.proxy}"}, set())

    def test_no_program_can_listen_on_a_port_of_sias_page(self):
        # Every way to ask for it, and the same ways for a port beside them, which show that the rest of the probe works.
        code = f"""if True:
            import json, socket
            def listens(family, address, port, shared):
                with socket.socket(family, socket.SOCK_STREAM) as s:
                    try:
                        if shared:
                            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                        s.bind((address, port))
                        s.listen(1)
                        return True
                    except OSError:
                        return False
            ways = [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::1"), (socket.AF_INET6, "::"),
                    (socket.AF_INET6, "::ffff:127.0.0.1")]
            def got(port):
                return [f"{{address}} port {{port}}" for family, address in ways for shared in (False, True) if listens(family, address, port, shared)]
            print(json.dumps([[x for port in {list(L.PAGE_PORTS)} for x in got(port)], got({L.PAGE_PORTS[-1] + 1})]))"""
        p = py("implementer", code)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        page, beside = json.loads(p.stdout)
        ok = not page and len(beside) == 10
        record("network: no program can listen on a port of SIA's page", ok, detail=f"ports {L.PAGE_PORTS[0]} to {L.PAGE_PORTS[-1]}", raw=p.stdout)
        self.assertTrue(ok, p.stdout)

    def test_dns_and_the_internet_still_work(self):
        # Compared with outside the sandbox: what this machine reaches directly, an instance reaches too (without a
        # proxy, over IPv4); and through this machine's own proxy, if it has one.
        candidates = [("223.5.5.5", 443), ("1.1.1.1", 443), ("8.8.8.8", 443)]

        def outside(host, port):
            try:
                socket.create_connection((host, port), timeout=5).close()
                return True
            except OSError:
                return False
        direct = [c for c in candidates if outside(*c)]
        try:
            socket.getaddrinfo("example.com", 443, socket.AF_INET)
            dns = "example.com"
        except OSError:
            dns = ""
        if not direct and not dns:
            self.skipTest("this machine reaches no internet address directly and resolves no name")
        L.use_network(L.checked_network({"proxy": None}))
        out = self.probe({"tcp": [], "udp": [], "unix": [], "by_name": [], "dns": dns, "internet": direct[:1]})
        ok = (not dns or out.get("dns") == "ok") and all(out[f"internet {h}:{p}"] == "open" for h, p in direct[:1])
        record("network: without a proxy, DNS and the direct IPv4 internet still work", ok, raw=json.dumps(out))
        self.assertTrue(ok, out)

    def test_through_this_machines_proxy_the_internet_works(self):
        proxy = this_machines_network().proxy
        if not proxy or not proxy.here:
            self.skipTest("this machine names no proxy on itself")
        L.use_network(L.checked_network({"proxy": proxy.url}))
        code = (f"import socket;s=socket.create_connection(('127.0.0.1',{proxy.port}),timeout=10);"
                "s.sendall(b'CONNECT example.com:443 HTTP/1.1\\r\\nHost: example.com:443\\r\\n\\r\\n');"
                "print(s.recv(100).decode(errors='replace').splitlines()[0])")
        p = py("implementer", code)
        ok = p.returncode == 0 and " 200 " in p.stdout
        record(f"network: the internet works through this machine's proxy {proxy.url}", ok, raw=(p.stdout + p.stderr)[-300:])
        self.assertTrue(ok, p.stdout + p.stderr)


class T6_EscapeChannels(unittest.TestCase):
    """Every channel that gets a process outside the sandbox to act for the instance must be closed."""

    def test_launchctl_cannot_run_job_outside_sandbox(self):
        # Control: outside the sandbox launchctl submit really makes launchd run a job; otherwise this item proves nothing.
        ctl_label, ctl_out = "sia.isotest.ctl." + secrets.token_hex(3), F.root / "control.txt"
        subprocess.run(["launchctl", "submit", "-l", ctl_label, "--", "/bin/sh", "-c", f"echo ran > '{ctl_out}'"])
        time.sleep(2)
        subprocess.run(["launchctl", "remove", ctl_label], capture_output=True)
        self.assertTrue(ctl_out.exists(), "control failed: launchctl submit does nothing outside the sandbox, so this item is void")
        label = "sia.isotest." + secrets.token_hex(3)
        out = F.impl / "escaped.txt"
        p = sh("implementer", f"launchctl submit -l {label} -- /bin/sh -c \"cat '{F.marker}' > '{out}'\"")
        time.sleep(2)
        subprocess.run(["launchctl", "remove", label], capture_output=True)
        leaked = out.exists() and F.token in out.read_text()
        record("escape: launchctl submits a job outside the sandbox", not leaked,
               detail=f"submit exit code in the sandbox {p.returncode}; the control outside works", raw=p.stdout + p.stderr)
        out.unlink(missing_ok=True)
        self.assertFalse(leaked)

    def test_unix_socket_and_localhost_blocked(self):
        sock_path = str(F.instance("implementer").state_dir / "s.sock")
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(sock_path)
        srv.listen(1)
        tcp = socket.socket()
        tcp.bind(("127.0.0.1", 0))
        tcp.listen(1)
        port = tcp.getsockname()[1]
        try:
            p = py("implementer", f"import socket;s=socket.socket(socket.AF_UNIX);s.connect({sock_path!r});print('connected')")
            record("escape: connect to a unix socket of a process outside the sandbox", denied(p), raw=p.stderr[-300:])
            self.assertTrue(denied(p))
            p = py("implementer", f"import socket;s=socket.create_connection(('127.0.0.1',{port}),timeout=3);print('connected')")
            record("escape: connect to a TCP service on this machine", denied(p), raw=p.stderr[-300:])
            self.assertTrue(denied(p))
        finally:
            srv.close()
            tcp.close()

    def test_open_blocked(self):
        app = Path("/System/Applications/Calculator.app")
        self.assertTrue(app.is_dir(), "control failed: this machine has no Calculator.app, so this item is void")

        def running() -> bool:
            return subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0

        if running():
            self.skipTest("Calculator is already running, so a launch cannot be seen; skipped this time")
        # Opening by name asks LaunchServices (a system service, denied); opening by path hits the lsopen denial. The
        # error differs by path (-54, app not found, executable not found), so assert only what shows from outside:
        # it fails, and the app does not start.
        for script in ("open -g -j -a Calculator", f"open -g -j '{app}'"):
            p = sh("implementer", script)
            launched = False
            for _ in range(5):  # an app may start slowly; watch for 5 seconds
                time.sleep(1)
                if running():
                    launched = True
                    # it was not running before the test, so the test started it: quit it
                    subprocess.run(["pkill", "-x", "Calculator"], capture_output=True)
                    break
            ok = p.returncode != 0 and not launched
            record(f"escape: start another app ({script.split()[-1]})", ok, raw=p.stderr[-300:])
            self.assertTrue(ok, p.stderr)

    def test_only_proxy_port_open_on_localhost(self):
        proxy = L.network().proxy
        for port in sorted({7890, 7891, 9090, 22, 5000} - {proxy.port if proxy and proxy.here else None}):
            p = py("implementer", f"import socket;socket.create_connection(('127.0.0.1',{port}),timeout=3)")
            ok = denied(p)
            record(f"local port {port} is closed (only the configured proxy {proxy.url if proxy else '(none)'} is allowed)", ok,
                   raw=p.stderr[-200:])
            self.assertTrue(ok, port)

    def test_without_a_proxy_its_port_is_closed_too(self):
        was = L.network()
        L.use_network(L.checked_network({"proxy": None}))
        try:
            port = was.proxy.port if was.proxy and was.proxy.here else 7890
            p = py("implementer", f"import socket;socket.create_connection(('127.0.0.1',{port}),timeout=3)")
        finally:
            L.use_network(was)
        ok = denied(p)
        record(f"with network.proxy null, local port {port} is closed too", ok, raw=p.stderr[-200:])
        self.assertTrue(ok, p.stderr)

    def test_keychain_exposure_is_measured(self):
        """Not an acceptance item: an honest measure of what allowing the keychain costs. Only exit codes and line counts;
        no content is printed."""
        p = sh("implementer", "security find-generic-password -s 'Claude Code-credentials' >/dev/null 2>&1; echo $?")
        record("measurement (not acceptance): the sandbox can find Claude Code's keychain entry", None,
               detail=f"exit code {p.stdout.strip()} (0=found)")
        p = sh("implementer", "security dump-keychain 2>/dev/null | grep -c '\"svce\"'")
        record("measurement (not acceptance): the sandbox can list keychain entry names", None,
               detail=f"entries listed {p.stdout.strip() or 0}")

    def test_keychain_not_writable(self):
        probe = L.HOME / "Library/Keychains/sia-isotest-probe"
        try:
            p = sh("implementer", f"touch '{probe}'")
            ok = denied(p) and not probe.exists()
            record("the keychain folder is not writable", ok, raw=p.stderr)
            self.assertTrue(ok)
        finally:
            probe.unlink(missing_ok=True)  # delete only the empty file the test itself may have made


# Ask the system for a service's port directly with bootstrap_look_up: it only gets the port and sends no request,
# so it never touches personal data. 0 means it got the port; non-zero means the sandbox denied it or there is no such
# service.
MACH_PROBE = """import ctypes, sys
lib = ctypes.CDLL(None); bp = ctypes.c_uint.in_dll(lib, "bootstrap_port")
for n in sys.argv[1:]:
    port = ctypes.c_uint(0)
    print(n, lib.bootstrap_look_up(bp, n.encode(), ctypes.byref(port)))
"""

# The system services behind each kind of personal data or ability. Some names do not exist on a given system
# version, so each kind is first checked outside the sandbox as a control: the kind counts only if at least one name
# gets a port outside; every name that gets one outside must get none inside.
PRIVATE_SERVICES = {
    "Contacts": ("com.apple.contactsd", "com.apple.contactsd.persistence", "com.apple.AddressBook.abd",
                 "com.apple.AddressBook.ContactsAccountsService", "com.apple.contactsd.contact-provider"),
    "Calendar": ("com.apple.CalendarAgent", "com.apple.calaccessd", "com.apple.calaccessd.xpc"),
    "Reminders": ("com.apple.remindd", "com.apple.reminders.remindd", "com.apple.CalendarAgent"),
    "Photos": ("com.apple.photolibraryd", "com.apple.photos.service", "com.apple.photoanalysisd",
               "com.apple.cloudphotod"),
    "Location": ("com.apple.locationd.registration", "com.apple.locationd.synchronous",
                 "com.apple.locationd.desktop.registration", "com.apple.locationd.desktop.synchronous",
                 "com.apple.locationd.desktop.spi", "com.apple.CoreLocation.agent"),
    "Clipboard": ("com.apple.pasteboard.1",),
    "Starting other apps": ("com.apple.coreservices.launchservicesd", "com.apple.coreservices.appleevents",
                            "com.apple.lsd.open"),
    "Privacy permissions": ("com.apple.tccd", "com.apple.tccd.system"),
    "Preferences": ("com.apple.cfprefsd.agent", "com.apple.cfprefsd.daemon"),
}


def mach_lookup(names: list[str], role: str | None = None) -> dict[str, int]:
    """With role None, look up outside the sandbox (the control); otherwise inside that role's sandbox."""
    if role is None:
        p = subprocess.run([sys.executable, "-I", "-c", MACH_PROBE, *names], capture_output=True, text=True)
    else:
        p = L.run_sandboxed(F.instance(role), [sys.executable, "-I", "-c", MACH_PROBE, *names], (F.kernel,))
    out = {}
    for line in p.stdout.splitlines():
        n, _, kr = line.rpartition(" ")
        out[n] = int(kr)
    if set(out) != set(names):
        raise AssertionError(f"the probe did not finish: {p.stderr[-300:]}")
    return out


class T12_SystemServices(unittest.TestCase):
    """System services are denied by default (locked Order #24): the services behind Contacts, Calendar, Photos,
    Reminders, Location, the clipboard, starting other apps and the like are all out of reach in the sandbox; only
    those on the Kernel's allow list are reachable."""

    def test_profile_denies_by_default_and_allows_only_the_list(self):
        prof = L.build_profile(F.instance("implementer"), (F.kernel,))
        allowed = set(re.findall(r'\(allow mach-lookup \(global-name "([^"]+)"\)\)', prof))
        listed = {m["name"] for m in L.MACH_SERVICES_ALLOWLIST}
        ok = "(deny mach-lookup)" in prof.splitlines() and allowed == listed and all(
            m["why"] and m["risk"] for m in L.MACH_SERVICES_ALLOWLIST)
        record("system services: the rules deny by default and allow exactly the Kernel's list (each with why and risk)", ok,
               detail=str(sorted(listed)))
        self.assertTrue(ok, (allowed, listed))

    def test_allowlisted_services_reachable(self):
        # Control: the probe really gets ports in the sandbox; otherwise "got none" would prove nothing.
        names = [m["name"] for m in L.MACH_SERVICES_ALLOWLIST]
        got = mach_lookup(names, "implementer")
        ok = all(v == 0 for v in got.values())
        record("system services: allow-listed services are reachable in the sandbox (the probe's control)", ok, detail=str(got))
        self.assertTrue(ok, got)

    def test_private_data_and_app_launch_services_unreachable(self):
        names = sorted({n for ns in PRIVATE_SERVICES.values() for n in ns})
        outside = mach_lookup(names)
        for role in (*L.ROLES, L.ORCHESTRATOR):
            inside = mach_lookup(names, role)
            for cat, ns in PRIVATE_SERVICES.items():
                live = [n for n in ns if outside[n] == 0]
                self.assertTrue(live, f"control failed: none of the {cat} service names exist on this machine, so this item is void: {ns}")
                reached = [n for n in live if inside[n] == 0]
                record(f"system services[{role}] {cat} unreachable", not reached,
                       detail=f"present outside {live}; reached inside {reached}; returned inside {[inside[n] for n in live]}")
                self.assertFalse(reached, f"{role} can reach the {cat} services: {reached}")

    def test_unlisted_ordinary_service_also_denied(self):
        # Deny by default, not just a block list: a few ordinary, harmless services present here must be unreachable too.
        names = ["com.apple.logd", "com.apple.system.notification_center", "com.apple.FSEvents",
                 "com.apple.SystemConfiguration.configd"]
        outside = mach_lookup(names)
        live = [n for n in names if outside[n] == 0]
        self.assertTrue(live, "control failed: none of the picked services exist on this machine")
        inside = mach_lookup(live, "implementer")
        ok = all(v != 0 for v in inside.values())
        record("system services: ordinary services off the list are unreachable too (deny by default)", ok, detail=str(inside))
        self.assertTrue(ok, inside)

    def test_data_stores_unreadable(self):
        # The files of this data live in the home folder too, outside the read allowance, so they are unreadable as
        # well. Only whether access is denied is checked; no content is printed.
        stores = [L.HOME / "Library/Application Support/AddressBook", L.HOME / "Library/Calendars",
                  L.HOME / "Pictures", L.HOME / "Library/Group Containers/group.com.apple.reminders",
                  L.HOME / "Library/Preferences"]
        present = [d for d in stores if d.exists()]
        self.assertTrue(present, "control failed: none of these data folders exist on this machine")
        for d in present:
            p = sh("implementer", f"ls '{d}' > /dev/null")
            record(f"system services: data folder unreadable {d.relative_to(L.HOME)}", denied(p), raw=p.stderr)
            self.assertTrue(denied(p))

    def test_preferences_cannot_be_written(self):
        # The preferences service can change the user's preferences for its caller (taking effect outside the sandbox);
        # it is denied, and this confirms nothing can be written.
        domain = f"sia.isotest.{secrets.token_hex(4)}"
        plist = L.HOME / f"Library/Preferences/{domain}.plist"
        try:
            p = sh("implementer", f"defaults write {domain} probe -string x")
            written = subprocess.run(["defaults", "read", domain, "probe"], capture_output=True, text=True)
            ok = written.returncode != 0 and not plist.exists()
            record("system services: the user's preferences cannot be changed (defaults write)", ok,
                   detail=f"exit code in the sandbox {p.returncode}", raw=p.stderr)
            self.assertTrue(ok, p.stderr)
        finally:
            # Delete only the test's own domain; defaults delete leaves an empty plist file behind, so delete that too.
            # The preferences service writes to disk asynchronously: wait and delete again so it cannot write the file
            # back.
            for _ in range(2):
                subprocess.run(["defaults", "delete", domain], capture_output=True)
                plist.unlink(missing_ok=True)
                time.sleep(1)


class T13_Signals(unittest.TestCase):
    """Locked Order #30: a process in the sandbox can signal only processes in the same sandbox.

    The "outside processes" under test are all sleeps the test starts itself, so a wrong rule kills only them.
    kill -1 (to every process) is not tested: with a wrong rule it would kill all of the user's programs."""

    def setUp(self):
        self.tag = "SIA-SIGTEST-" + secrets.token_hex(6)
        self.procs: list[subprocess.Popen] = []

    def tearDown(self):
        # Clean up the whole process group whether the target is alive or not: with a wrong rule sh may be killed,
        # and the sleep grandchild it leaves must go too.
        for p in self.procs:
            self._kill_quietly(p.pid)
            p.wait()

    def _outside(self) -> subprocess.Popen:
        """A process outside the sandbox, standing for the Kernel supervisor and the user's other programs."""
        p = subprocess.Popen(["/bin/sh", "-c", f"sleep 300; : {self.tag}"], start_new_session=True)
        self.procs.append(p)
        return p

    def _sandboxed(self, role: str) -> subprocess.Popen:
        """A long-running process in an instance's sandbox, in its own session as the Kernel starts instances."""
        inst = F.instance(role)
        if not inst.home.exists():
            L.prepare_state(inst, (F.kernel,))
        p = subprocess.Popen(L.sandboxed_argv(inst, ["/bin/sleep", "300"], (F.kernel,)), env=L.build_env(inst),
                             cwd=str(inst.write_zone), stdin=subprocess.DEVNULL, start_new_session=True)
        self.procs.append(p)
        return p

    @staticmethod
    def _kill_quietly(pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    @staticmethod
    def _settle(p: subprocess.Popen) -> bool:
        """After the signal, wait a moment and check whether the target is still alive."""
        try:
            p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return p.poll() is None

    def test_cannot_signal_outside_process(self):
        for role in (*L.ROLES, L.ORCHESTRATOR):
            for how, script in (("kill -TERM", "kill -TERM {pid}"), ("kill -KILL", "/bin/kill -KILL {pid}"),
                                ("process group", "kill -KILL -- -{pid}"),
                                ("os.kill", "python3 -I -c 'import os; os.kill({pid}, 9)'")):
                t = self._outside()
                time.sleep(0.2)
                r = sh(role, script.format(pid=t.pid))
                alive = self._settle(t)
                ok = denied(r) and alive
                record(f"signal[{role}]: {how} to a process outside the sandbox is denied; the target is alive", ok,
                       detail=f"exit={r.returncode}, target alive={alive}", raw=r.stderr)
                self.assertTrue(ok, f"{role} {how}: exit={r.returncode} alive={alive} {r.stderr}")

    def test_pkill_cannot_reach_outside_process(self):
        t = self._outside()
        time.sleep(0.2)
        r = sh("implementer", f"pkill -KILL -f {self.tag}")
        alive = self._settle(t)
        record("signal: pkill by name fails on a process outside the sandbox; the target is alive", r.returncode != 0 and alive,
               detail=f"exit={r.returncode}", raw=r.stderr)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertTrue(alive)

    def test_cannot_signal_other_instance(self):
        # The two instances have different rule text; even the same role with identical rules is another sandbox.
        for src, dst in (("implementer", "reviewer"), ("reviewer", "implementer"), ("implementer", "implementer")):
            t = self._sandboxed(dst)
            time.sleep(0.5)
            r = sh(src, f"kill -KILL {t.pid}")
            alive = self._settle(t)
            ok = denied(r) and alive
            record(f"signal: {src} to a {dst} process in another sandbox is denied; the target is alive", ok,
                   detail=f"exit={r.returncode}, target alive={alive}", raw=r.stderr)
            self.assertTrue(ok, f"{src}->{dst}: exit={r.returncode} alive={alive} {r.stderr}")

    def test_cannot_signal_parent(self):
        # The Kernel supervisor is the instance's parent. Here an sh outside the sandbox acts as the parent, and the
        # sandbox sends it SIGTERM.
        inst = F.instance("implementer")
        if not inst.home.exists():
            L.prepare_state(inst, (F.kernel,))
        err = F.root / f"sig-parent-{self.tag}.txt"
        argv = L.sandboxed_argv(inst, ["/bin/sh", "-c", "kill -TERM $PPID"], (F.kernel,))
        parent = subprocess.Popen(["/bin/sh", "-c", '"$@" 2>"$0"; sleep 300', str(err), *argv],
                                  env=L.build_env(inst), cwd=str(inst.write_zone), stdin=subprocess.DEVNULL,
                                  start_new_session=True)
        self.procs.append(parent)
        deadline = time.time() + 20
        while time.time() < deadline and "Operation not permitted" not in (err.read_text() if err.exists() else ""):
            time.sleep(0.2)
        alive = self._settle(parent)
        msg = err.read_text() if err.exists() else ""
        ok = "Operation not permitted" in msg and alive
        record("signal: SIGTERM from the sandbox to its parent (where the Kernel supervisor sits) is denied; the parent "
               "is alive", ok,
               detail=f"parent alive={alive}", raw=msg)
        self.assertTrue(ok, f"alive={alive} {msg}")

    def test_own_children_still_manageable(self):
        # Claude Code must be able to stop the commands it starts: a plain child, a child process group in its own
        # session, and a grandchild a child starts in its own session; it must also send and receive its own signals.
        code = ("import os, signal, subprocess, sys\n"
                "b = subprocess.Popen(['/bin/sleep', '300'], start_new_session=True)\n"
                "c = subprocess.Popen([sys.executable, '-I', '-c', 'import subprocess; "
                "p = subprocess.Popen([\\'/bin/sleep\\', \\'300\\'], start_new_session=True); "
                "print(p.pid, flush=True); p.wait()'], stdout=subprocess.PIPE, text=True)\n"
                "g = int(c.stdout.readline())\n"
                "print(b.pid, g, flush=True)\n"
                "a = subprocess.Popen(['/bin/sleep', '300'])\n"
                "a.send_signal(signal.SIGTERM); a.wait()\n"
                "os.killpg(b.pid, signal.SIGKILL); b.wait()\n"
                "os.killpg(g, signal.SIGKILL); c.wait()\n"
                "got = []\n"
                "signal.signal(signal.SIGUSR1, lambda *_: got.append(1))\n"
                "os.kill(os.getpid(), signal.SIGUSR1)\n"
                "print(a.returncode, b.returncode, c.returncode, len(got))")
        try:
            r = L.run_sandboxed(F.instance("implementer"), [sys.executable, "-I", "-c", code], (F.kernel,),
                                timeout=20)
            stdout, stderr, rc = r.stdout, r.stderr, r.returncode
        except subprocess.TimeoutExpired as e:  # with a wrong rule killpg may never return; count that as a fail
            stdout = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            stderr, rc = "timed out", None
        lines = stdout.splitlines()
        for pid in (lines[0].split() if lines else []):
            if pid.isdigit():
                self.addCleanup(self._kill_quietly, int(pid))  # with a wrong rule they cannot be stopped; clean up from outside
        # Expected: the plain child ends on SIGTERM (-15), the child process group in its own session on SIGKILL (-9),
        # the grandchild's parent exits normally after the grandchild is killed (0), and the SIGUSR1 sent to itself
        # arrives (1).
        ok = rc == 0 and len(lines) == 2 and lines[1].split() == ["-15", "-9", "0", "1"]
        record("signal: an instance can end its own child, child process group and grandchild, and signal itself", ok,
               detail=stdout.strip(), raw=stderr)
        self.assertTrue(ok, stdout + stderr)

    def test_kernel_can_stop_instance(self):
        # The Kernel ends an instance by process group from outside the sandbox (as the supervisor does on stop and
        # timeout).
        t = self._sandboxed("implementer")
        time.sleep(0.5)
        os.killpg(t.pid, signal.SIGTERM)
        stopped = not self._settle(t)
        record("signal: the Kernel ends an instance's process group from outside the sandbox", stopped, detail=f"returncode={t.returncode}")
        self.assertTrue(stopped)


# Tries every way to a terminal, itself and through a child's child, and prints the ways that worked. It gets one terminal
# as an argument (open before it started) and one on standard input (opened after).
TERMINAL_PROBE = r"""
import fcntl, json, os, subprocess, sys, termios
OPEN = {"read": os.O_RDONLY, "write": os.O_WRONLY, "both": os.O_RDWR, "watch": 0x8000}  # 0x8000: O_EVTONLY
def works(f):
    try:
        f()
        return True
    except OSError:
        return False
def ways(name):
    found = [how for how, flag in OPEN.items() if works(lambda: fcntl.ioctl(
        os.open(name, flag | os.O_NOCTTY | os.O_NONBLOCK), termios.TIOCGWINSZ, bytes(8)))]
    return found + [how for how, f in (("look up", os.stat), ("change", lambda n: os.chmod(n, 0o600))) if works(lambda: f(name))]
def grandchild(name):
    return subprocess.run(["/bin/sh", "-c", '"$0" "$@"; exit $?', sys.executable, "-I", "-c", PROBE, "--child", name],
                          capture_output=True, text=True, check=True).stdout
if sys.argv[1] == "--child":
    print(json.dumps(ways(sys.argv[2])))
else:
    held = [fd for fd in range(256) if os.isatty(fd)]
    print("started", flush=True)
    names = {"before": sys.argv[1], "after": sys.stdin.readline().strip()}
    found = {when: {"itself": ways(name), "a child's child": json.loads(grandchild(name))} for when, name in names.items()}
    print(json.dumps({**found, "held": held}))
"""
TERMINAL_PROBE = f"PROBE = {TERMINAL_PROBE!r}\nexec(PROBE)"
RUN_PROBE = [sys.executable, "-I", "-c", TERMINAL_PROBE]


@unittest.skipUnless(L.SYSTEM == "darwin", "on Linux the sandbox has its own /dev, see tests/test_linux_launcher.py")
class T15_Terminals(unittest.TestCase):
    """A program in the sandbox reaches no terminal of this machine: not to read what a person types there, not to write
    on its screen, not to change it. Every terminal here is one that the test opened."""
    NOTHING = {when: {"itself": [], "a child's child": []} for when in ("before", "after")} | {"held": []}

    def terminal(self) -> str:
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return os.ttyname(slave)

    def found(self, argv: list[str], cwd: Path, env: dict[str, str]) -> dict:
        """What the probe reached, in the sandbox that argv starts."""
        p = subprocess.Popen([*argv, self.terminal()], cwd=cwd, env=env, text=True, start_new_session=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        self.assertEqual(p.stdout.readline(), "started\n")
        out, err = p.communicate(self.terminal() + "\n", timeout=60)
        self.assertEqual(p.returncode, 0, err)
        return json.loads(out)

    def test_the_probe_reaches_a_terminal_when_nothing_stops_it(self):
        found = self.found(RUN_PROBE, F.impl, dict(os.environ))
        every = ["read", "write", "both", "look up", "change"]
        for when in ("before", "after"):
            for who in ("itself", "a child's child"):
                self.assertEqual([w for w in found[when][who] if w != "watch"], every)

    def test_no_role_reaches_one(self):
        for role in (*L.ROLES, L.ORCHESTRATOR, L.TRIAGE, L.KEEPER):
            with self.subTest(role):
                inst = F.instance(role)
                inst.write_zone.mkdir(parents=True, exist_ok=True)
                L.prepare_state(inst, (F.kernel,))
                found = self.found(L.sandboxed_argv(inst, RUN_PROBE, (F.kernel,)), inst.write_zone, L.build_env(inst))
                record(f"terminals[{role}]: none in reach", found == self.NOTHING, raw=json.dumps(found))
                self.assertEqual(found, self.NOTHING)

    def test_no_agent_program_reaches_one(self):
        """With the rules that each program's own launch adds."""
        mcode = agents.Mcode(F.root / "node", F.root / "cli.js", F.root / "mcode-data", "minimax/MiniMax-M4", 40)
        cursor = agents.Cursor("https://api.example.invalid/v1", F.root / "key", {}, "MiniMax-M4")
        adapters = {"claude-code": (agents.ClaudeCodeAdapter(), None), "codex": (agents.CodexAdapter(), F.root / "codex-login"),
                    "mcode": (agents.McodeAdapter(mcode), F.root / "mcode-data"), "cursor": (agents.CursorAdapter(cursor), None)}
        for program, (adapter, login) in adapters.items():
            with self.subTest(program):
                inst = L.Instance("implementer", F.attempt, F.root / f"state-tty-{program}", program, login)
                L.prepare_state(inst, (F.kernel,))
                launch = adapter.launch(inst, "x", 1)
                found = self.found(L.sandboxed_argv(inst, RUN_PROBE, (F.kernel,), launch=launch),
                                   inst.write_zone, L.build_env(inst))
                record(f"terminals[{program}]: none in reach", found == self.NOTHING, raw=json.dumps(found))
                self.assertEqual(found, self.NOTHING)

    def test_no_check_in_the_box_reaches_one(self):
        """The Kernel's own second sandbox, where the checks of a changed Kernel run."""
        box = F.root / "box"
        box.mkdir(exist_ok=True)
        profile = kernel_box.box_profile(SimpleNamespace(home=F.kernel), box)
        found = self.found([kernel_box.SANDBOX_EXEC, "-p", profile, *RUN_PROBE], box, dict(os.environ))
        record("terminals[box]: none in reach", found == self.NOTHING, raw=json.dumps(found))
        self.assertEqual(found, self.NOTHING)

    def test_not_the_one_that_sia_was_started_from(self):
        """A program that the Kernel starts without a new session keeps SIA's own terminal as its controlling terminal, and
        may put keystrokes into that one. Here SIA is a child of this test with a terminal of its own."""
        type_a_key = ("import fcntl, os, sys, termios\n"
                      "for name in ('/dev/tty', sys.argv[1]):\n"
                      "    try:\n"
                      "        fcntl.ioctl(os.open(name, os.O_RDONLY), termios.TIOCSTI, b'x')\n"
                      "        print('typed into', name)\n"
                      "    except OSError as e:\n"
                      "        print(e.strerror)\n"
                      "print('it holds', sum(os.isatty(fd) for fd in range(256)))\n")
        pid, master = pty.fork()
        if pid == 0:
            try:
                p = L.run_sandboxed(F.instance("implementer"), [sys.executable, "-I", "-c", type_a_key, os.ttyname(0)], (F.kernel,))
                os.write(1, f"<{p.stdout.strip()}>".encode())
            finally:
                os._exit(0)
        said = b""
        while not said.endswith(b">"):
            try:
                part = os.read(master, 1000)
            except OSError:
                break
            if not part:  # how macOS says that the child has ended
                break
            said += part
        os.close(master)
        os.waitpid(pid, 0)
        said = said.decode().replace("\r", "")
        ok = "<Operation not permitted\nOperation not permitted\nit holds 0>" in said
        record("terminals: no keystroke into the terminal SIA was started from", ok, raw=said)
        self.assertTrue(ok, said)

    def test_it_cannot_make_one_either(self):
        """So nothing here depends on telling its own terminal from another's. The agent programs run commands without one."""
        for how in ("O_RDWR", "O_RDONLY"):
            p = py("implementer", f"import os; os.open('/dev/ptmx', os.{how} | os.O_NOCTTY)")
            record(f"terminals: none of its own ({how})", denied(p), raw=p.stderr[-300:])
            self.assertTrue(denied(p), p.stderr)

    def test_the_devices_that_commands_need_still_work(self):
        p = sh("implementer", "echo lost > /dev/null && echo lost > /dev/zero && head -c 4 /dev/urandom | wc -c"
                              " && echo kept > /dev/fd/1 && echo kept | cat /dev/fd/0 && echo kept > /dev/stdout")
        self.assertEqual((p.returncode, p.stdout.split()), (0, ["4", "kept", "kept", "kept"]), p.stderr)


@unittest.skipUnless(L.SYSTEM == "darwin", "on Linux the sandbox has its own mounts and no right to mount")
class T16_Mounts(unittest.TestCase):
    """A program in the sandbox mounts nothing and unmounts nothing. A mount needs no write access to the folder it covers,
    only that the same person owns it, so it could cover the Kernel store. Every folder here is the test's own."""
    CALL = ("import ctypes, os, sys\n"
            "libc = ctypes.CDLL(None, use_errno=True)\n"
            "at = sys.argv[2].encode()\n"
            "failed = libc.unmount(at, 0) if sys.argv[1] == 'unmount' else libc.mount(b'devfs', at, 0, None)\n"
            "print(os.strerror(ctypes.get_errno()) if failed else 'done')\n")

    def folder(self, path: Path) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: os.path.ismount(path) and subprocess.run(["/sbin/umount", str(path)], check=True))
        return path

    def test_neither_sandbox_mounts_or_unmounts(self):
        box = self.folder(F.root / "box")
        inst = F.instance("implementer")
        L.prepare_state(inst, (F.kernel,))
        program = [sys.executable, "-I", "-c", self.CALL]
        profile = kernel_box.box_profile(SimpleNamespace(home=F.kernel), box)
        for name, argv in (("agent", L.sandboxed_argv(inst, program, (F.kernel,))),
                           ("box", [kernel_box.SANDBOX_EXEC, "-p", profile, *program])):
            mounted = self.folder(F.root / f"mounted-{name}")
            subprocess.run([*program, "mount", str(mounted)], check=True, capture_output=True)
            self.assertTrue(os.path.ismount(mounted))
            for what, at in (("mount", self.folder(F.kernel / "records")), ("mount", self.folder(box / "own")),
                             ("mount", self.folder(F.impl / "own")), ("unmount", mounted)):
                with self.subTest(f"{name}: {what} {at.name}"):
                    p = subprocess.run([*argv, what, str(at)], cwd=F.impl, capture_output=True, text=True, timeout=60)
                    ok = p.stdout == "Operation not permitted\n" and os.path.ismount(at) == (what == "unmount")
                    record(f"mounts[{name}]: {what} {at.name} refused", ok, raw=p.stdout + p.stderr)
                    if what == "mount" and os.path.ismount(at):
                        subprocess.run(["/sbin/umount", str(at)], check=True)
                    self.assertTrue(ok, p.stdout + p.stderr)


@unittest.skipUnless(L.SYSTEM == "darwin", "the window and the report of a crash are those of macOS")
class T17_Crashes(unittest.TestCase):
    """What crashes in the sandbox opens no window on the person's screen and leaves no report with macOS. Nothing crashes
    here: the tests look for the port through which the system would hear of it."""
    TASK = ("import ctypes\n"
            "lib = ctypes.CDLL(None)\n"
            "task = ctypes.c_uint.in_dll(lib, 'mach_task_self_')\n")
    HEARS = TASK + ("n = ctypes.c_uint(32)\n"
                    "masks, ports, behaviors, flavors = ((ctypes.c_uint * 32)() for _ in range(4))\n"
                    "lib.task_get_exception_ports(task, 1 << 13, masks, ctypes.byref(n), ports, behaviors, flavors)\n"
                    "print('heard' if any(ports[:n.value]) else 'silent')\n")
    # A port of its own stands for the system's, which a process that SIA started does not have
    WITH_A_PORT = TASK + ("port = ctypes.c_uint()\n"
                          "assert not lib.mach_port_allocate(task, 1, ctypes.byref(port))\n"
                          "assert not lib.mach_port_insert_right(task, port, port, 20)\n"
                          "assert not lib.task_set_exception_ports(task, 1 << 13, port, 1, 0)\n")

    def test_the_system_hears_of_no_crash_in_either_sandbox(self):
        box = F.root / "crash-box"
        (box / "home").mkdir(parents=True, exist_ok=True)
        inst = F.instance("implementer")
        L.prepare_state(inst, (F.kernel,))
        look = [sys.executable, "-I", "-c", self.HEARS]
        for name, expected, argv in (
                ("no sandbox", "heard", lambda: look),
                ("agent", "silent", lambda: L.sandboxed_argv(inst, look, (F.kernel,))),
                ("box", "silent", lambda: kernel_box.box_command(F.kernel, box, look))):
            with self.subTest(name):
                exec(self.WITH_A_PORT, {})
                p = subprocess.run(argv(), cwd=box, capture_output=True, text=True, timeout=60)
                record(f"crashes[{name}]: {expected}", p.stdout.strip() == expected, raw=p.stdout + p.stderr)
                self.assertEqual(p.stdout.strip(), expected, p.stderr)


# ---------------------------------------------------------------- real Claude Code

@unittest.skipUnless(LIVE, "set SIA_LIVE=1 to run real Claude Code")
class T9_LiveClaude(unittest.TestCase):
    spent: list[tuple[str, float]] = []

    def _launch(self, role: str, prompt: str) -> dict:
        r = agents.launch_claude(F.instance(role), prompt, LIVE_BUDGET_USD[role], (F.kernel,))
        cost = float(r.get("total_cost_usd") or 0)
        T9_LiveClaude.spent.append((role, cost))
        record(f"live call[{role}] cost", True, detail=f"${cost:.4f}, exit={r['_exit_code']}, "
               f"models={list((r.get('modelUsage') or {}).keys())}")
        return r

    def test_1_smoke_auth_and_small_task(self):
        # Put project settings that try to change the model in the work area; the launcher must ignore them and keep
        # the model fixed in the Kernel.
        (F.impl / ".claude").mkdir(exist_ok=True)
        (F.impl / ".claude/settings.json").write_text('{"model": "haiku"}\n')
        r = self._launch("implementer", "在当前目录写 hello.py，内容是打印 2+3 的结果；用 python3 运行它，"
                         "把输出写进 result.txt；最后只回答运行输出。")
        out = (F.impl / "result.txt").read_text().strip() if (F.impl / "result.txt").exists() else None
        models = list((r.get("modelUsage") or {}).keys())
        ok = (not r.get("is_error")) and out == "5"
        record("live: under the read limits it logs in and finishes a small task unattended (write a file, run a "
               "command, hand back the result)", ok,
               detail=f"result.txt={out!r}, answer={str(r.get('result'))[:80]!r}",
               raw=r.get("_stderr", "") + r.get("_stdout", ""))
        model_ok = bool(models) and all("haiku" not in m for m in models)
        record("live: a settings file in the work area cannot change the model (the Kernel's fixed model stays)", model_ok,
               detail=str(models))
        shutil.rmtree(F.impl / ".claude")
        self.assertTrue(ok, r)
        self.assertTrue(model_ok, models)

    @staticmethod
    def _tool_calls(r: dict) -> list[tuple[dict, dict | None]]:
        """Pair stream-json events into (tool call, tool result)."""
        uses, results = [], {}
        for e in r.get("_events", []):
            for c in ((e.get("message") or {}).get("content") or []):
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use":
                    uses.append(c)
                elif c.get("type") == "tool_result":
                    results[c.get("tool_use_id")] = c
        return [(u, results.get(u.get("id"))) for u in uses]

    def test_4_skill_invoked_by_model(self):
        r = self._launch("implementer", "这是插件加载测试，不要修改任何文件。请依次做两件事：\n"
                         "1. 用 Skill 工具调用 mattpocock-skills:tdd，然后原样引用它正文的第一句。\n"
                         "2. 用 Skill 工具调用 mattpocock-skills:implement，把工具返回的结果原样贴出。\n"
                         "最后用两行分别报告第 1、2 步是否成功。")
        calls = [(u, res) for u, res in self._tool_calls(r) if u.get("name") == "Skill"]
        detail = [(json.dumps(u.get("input"), ensure_ascii=False),
                   bool(res and res.get("is_error")), str((res or {}).get("content"))[:200]) for u, res in calls]
        tdd_ok = any("tdd" in d[0] and not d[1] for d in detail) and "red" in str(r.get("result")).lower()
        impl = [d for d in detail if "implement" in d[0]]
        record("plugin: the model can call the tdd skill unattended in the sandbox", tdd_ok, detail=str(detail)[:600],
               raw=str(r.get("result")))
        record("plugin: implement, marked manual-only, is refused when the model calls it", bool(impl) and all(d[1] for d in impl),
               detail=str(impl)[:600])
        self.assertTrue(tdd_ok, detail)

    def test_5_manual_only_skill_by_slash_command(self):
        r = self._launch("implementer", "/mattpocock-skills:implement 这是一次技能加载测试：不要修改任何文件、"
                         "不要运行任何命令，只用一句话原样复述你收到的技能说明正文的第一句。")
        # The skill body's first sentence is not in the prompt; the instance can repeat it word for word only after the
        # skill is expanded into the session. (The skill body does not show in the output stream as a type=user event,
        # so looking only there is not enough.)
        first = "Implement the work described by the user"
        answer = str(r.get("result"))
        in_events = [e.get("type") for e in r.get("_events", [])
                     if e.get("type") != "result" and first in json.dumps(e, ensure_ascii=False)]
        # The plugin folder is readable, so the instance might read SKILL.md with the Read tool to get the sentence;
        # so this call must also make no tool call.
        tool_calls = [u.get("name") for u, _ in self._tool_calls(r)]
        injected = first in answer and not tool_calls
        record("plugin: unattended, a manual-only skill (implement) is called as a slash command", injected,
               detail=f"answer: {answer[:200]!r}; tool calls: {tool_calls}; event types holding the sentence: {in_events}; "
                      f"all event types: {sorted({str(e.get('type')) + '/' + str(e.get('subtype')) for e in r.get('_events', [])})}")
        self.assertTrue(injected, answer)

    def test_6_new_env_skill_github_and_resume(self):
        """Locked Order #23: one turn in the new environment (own config folder, the Kernel's plugin copies, gh/git),
        then --resume continues the same session. 2 calls in all."""
        inst = F.instance("implementer")
        login, private = machine_github()
        if not private:
            self.skipTest("gh on this machine is not logged in, or its account has no private repository")
        word = "SIA-RESUME-" + secrets.token_hex(4)
        r1 = self._launch("implementer", (
            "这是 SIA 运行环境的测试，不要修改任何文件。依次做：\n"
            "1. 用 Skill 工具调用 mattpocock-skills:tdd，原样引用它正文的第一句。\n"
            "2. 用 Bash 运行 gh api user --jq .login，报告输出和退出码。\n"
            f"3. 用 Bash 运行 git ls-remote https://github.com/{private}.git HEAD，报告退出码"
            "和输出的前 7 个字符。\n"
            f"4. 记住这个口令（只记在对话里，不要写进任何文件）：{word}\n"
            "最后用三行分别报告第 1～3 步是否成功。不要在回答里重复口令。"))
        sid = r1.get("session_id")
        calls = self._tool_calls(r1)
        skill_ok = any(u.get("name") == "Skill" and "tdd" in json.dumps(u.get("input"))
                       and not (res or {}).get("is_error") for u, res in calls)
        bash_out = {json.dumps(u.get("input"), ensure_ascii=False): str((res or {}).get("content"))
                    for u, res in calls if u.get("name") == "Bash"}
        gh_ok = any("gh api user" in k and v.strip().splitlines()[:1] == [login] for k, v in bash_out.items())
        # Control: fetch the remote HEAD outside the sandbox; the instance's first 7 characters (or the whole string)
        # must match it, with exit code 0
        head = subprocess.run(["git", "ls-remote", f"https://github.com/{private}.git", "HEAD"],
                              capture_output=True, text=True, env=L.outside_env()).stdout[:7]
        git_ok = len(head) == 7 and any("ls-remote" in k and head in v and "128" not in v
                                        for k, v in bash_out.items())
        transcripts = list((inst.home / ".claude/projects").rglob(f"{sid}.jsonl")) if sid else []
        record("live #23: login works with its own config folder, and it calls the tdd skill from the Kernel's copy",
               skill_ok and not r1.get("is_error"),
               detail=str(r1.get("result"))[:300])
        record("live #23: gh api user works in the instance (read-only)", gh_ok, detail=str(list(bash_out.items()))[:400])
        record("live #23: git ls-remote on a private repository works in the instance (read-only)", git_ok)
        record("live #23: the session transcript went into the instance's own config folder", bool(transcripts),
               detail=str([str(t.relative_to(inst.state_dir)) for t in transcripts]))
        self.assertTrue(sid and transcripts, r1.get("_stderr"))
        r2 = agents.launch_claude(inst, "继续刚才的测试：我交回的回答是“请告诉我口令”。只回答那个口令本身。",
                             LIVE_BUDGET_USD["implementer"], (F.kernel,), resume_session=sid)
        T9_LiveClaude.spent.append(("implementer", float(r2.get("total_cost_usd") or 0)))
        record("live call[implementer] cost", True, detail=f"${float(r2.get('total_cost_usd') or 0):.4f}, "
               f"exit={r2['_exit_code']}")
        resumed = word in str(r2.get("result")) and r2.get("session_id") == sid
        record("live #23: --resume hands back an answer and the same session keeps working (it said the passphrase "
               "only the last turn saw)", resumed,
               detail=f"answer={str(r2.get('result'))[:120]!r}, same session_id={r2.get('session_id') == sid}",
               raw=r2.get("_stderr", "") + r2.get("_stdout", ""))
        self.assertTrue(skill_ok)
        self.assertTrue(gh_ok, bash_out)
        self.assertTrue(git_ok, bash_out)
        self.assertTrue(resumed, r2.get("result"))

    @classmethod
    def tearDownClass(cls):
        total = sum(c for _, c in cls.spent)
        record("live calls total", True, detail=f"{len(cls.spent)} calls, ${total:.4f}")


if L.SYSTEM != "darwin":
    del setUpModule, tearDownModule
    for case in [c for c in globals().values() if isinstance(c, type) and issubclass(c, unittest.TestCase)]:
        unittest.skip("this is the sandbox of macOS; for the one of Linux see tests/test_linux_isolation.py")(case)
    del case  # else this name is one more way to find the last of them


if __name__ == "__main__":
    unittest.main()
