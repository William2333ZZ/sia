"""The Kernel's launcher: starts an instance with fixed rules under macOS sandbox-exec (bwrap on Linux).

This file belongs to the protected Kernel (ADR-0006, ADR-0007). The read and write allowlists are defined only here;
neither SIA's own part nor an agent instance can change them (the sandbox rules below enforce that). One launch of an
agent program is data (Launch): the adapter in kernel/agents.py gives its command line and model; any extra grants and
credentials it needs it picks by name from GRANTS and SECRETS here, and this file writes the rules (ADR-0017, note of 2026-12-13).

What an instance can touch:
- The Run folder (attempt_dir): readable. Its impl/ is the work copy, review/ is the reviewer's area;
  the implementer can write only impl/, the reviewer only review/.
- The instance state folder (state_dir): made by the Kernel; it holds the instance's fake home (whose .claude is this
  instance's own Claude config folder) and temp folder, readable and writable. A new start wipes and rebuilds it all;
  resuming a session keeps only the session record this launch asks to keep (Launch.keep) and rebuilds the rest.
- The paths in the allowlist READ_ALLOWLIST: read-only.
The home folder, other users' folders, external volumes and the system temp folders are never readable; nothing
outside the places above is writable.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from kernel import claude_login, egress, supply
from kernel.limits import ConfigError, NoRunMayStart

SYSTEM = sys.platform
HOME = Path(os.path.realpath(Path.home()))
KERNEL_CODE_DIR = Path(os.path.realpath(Path(__file__).parent))

# ---------------------------------------------------------------- launch settings (fixed)

ROLES = ("implementer", "reviewer")

# The Workflow (SIA's own part) also runs as a sandboxed process: it only decides "who does what next",
# can read the Run folder, can write only its own state folder, and cannot reach the Kernel's storage (Order #12).
ORCHESTRATOR = "orchestrator"

# The triage agent (ADR-0022): an agent instance that decides for the decision maker. It sits apart from this Run's
# implementer and reviewer: its own session; its Run folder is a separate folder of materials the Kernel makes (not
# the work copy, not the review copy); it can write only its review/.
TRIAGE = "triage"

# The keeper (ADR-0026): an instance the Kernel wakes on a timer to do routine work for the decision maker. It belongs to
# no Run: its Run folder is a separate folder of materials the Kernel makes (materials/ read-only); it can write only
# its review/. It only proposes; the Kernel checks each action and then does it (kernel/keeper.py).
KEEPER = "keeper"

# Instances may use only these built-in tools; no MCP server is loaded; only the "user" settings layer is read (the
# settings in the fake home made new each time, written by the Kernel); project/local settings in the working folder
# are ignored, so an instance cannot change the next launch's settings by putting a settings file in its own area.
# Skill and Agent serve the mattpocock-skills workflows (the skills themselves, and the sub-agents that skills such as
# code-review start); a sub-agent runs in the same process as the main instance, under the same sandbox.
ALLOWED_TOOLS = "Bash Read Edit Write Glob Grep Skill Agent"
# The keeper (ADR-0026) only reads materials and writes one JSON: no Bash (it cannot run commands, so no gh or curl),
# no sub-agents, no skills.
# Claude Code blocks these by its tool list, not the sandbox: the sandbox layer (reachable addresses, readable files)
# is the same as for other instances.
# The triage Agent and the core reviewer (which runs as TRIAGE) only read the material they are handed and write an
# answer: no Bash, no sub-agents, no skills (a skill can grant tools), so neither can run the material's code. In the
# live home's 81 triage calls before this, Bash only ever printed the four material files (Read does that).
TOOLS_BY_ROLE = {KEEPER: "Read Write Glob Grep", TRIAGE: "Read Write Edit Glob Grep"}
# Claude Code also reads the user settings in the instance's home, and a settings file can allow a tool or add a hook
# that runs a command. So for these roles the sandbox keeps them as the Kernel wrote them: the files, and the folders
# they sit in, cannot be written, moved or replaced (fixed_settings). No live instance ever wrote one (8,248 homes).
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")

# The plugins instances load (the user asked for mattpocock-skills in both instances). The Kernel holds a copy of a
# fixed version (kernel/vendor/mattpocock-skills, taken from plugin 1.3.2: .claude-plugin/, skills/ and the MIT
# LICENSE; node_modules and other files only the plugin's authors use are left out), loaded per session with --plugin-dir.
# The user upgrading or changing their own installed plugin does not affect SIA; only a Kernel change can change the copy.
# Before each Claude Code start the Kernel checks every copy against the sha256 in PLUGINS and refuses to start on any
# change (a file changed, added or removed, or a symlink). To change versions: replace the copy, put the new
# plugin_digest() value in PLUGINS, update ADR-0006.

# Files that may appear in the copy without counting as a change: Finder makes .DS_Store when it opens a folder; it is
# not skill content and Claude Code does not read it.
PLUGIN_COPY_IGNORED = (".DS_Store",)


class PluginCopyChanged(NoRunMayStart):
    """The plugin copy the Kernel holds does not match its registered digest; str() is a plain explanation for people."""


def plugin_digest(root: Path) -> str:
    """The plugin copy's content fingerprint: sorted by relative path, sha256 over each file's path and content.

    The copy should hold only regular files and folders; a symlink (it may point outside the copy) or any other
    special file raises at once. Files in PLUGIN_COPY_IGNORED do not count."""
    if root.is_symlink():
        raise PluginCopyChanged(f"The plugin copy folder itself is a symlink: {root}")
    h = hashlib.sha256()
    for p in sorted(root.rglob("*"), key=lambda q: q.relative_to(root).as_posix()):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            raise PluginCopyChanged(f"The plugin copy has a symlink: {rel}")
        if p.is_dir():
            h.update(rel.encode() + b"/\0")  # folders count too: a new empty folder is a change as well
            continue
        if p.name in PLUGIN_COPY_IGNORED and p.is_file():
            continue
        if not p.is_file():
            raise PluginCopyChanged(f"The plugin copy has something that is not a regular file: {rel}")
        h.update(rel.encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


@dataclass(frozen=True)
class KernelPlugin:
    """A plugin copy the Kernel holds and loads into every Claude Code instance with --plugin-dir."""

    name: str  # the plugin's own name, as instances call its skills: /<name>:<skill>
    copy: Path
    version: str
    sha256: str  # plugin_digest(copy) of the copy as it was vendored

    def verify(self) -> None:
        """Refuse to launch, naming this copy, when it differs from its registered digest."""
        held = f"the skill copy the Kernel holds ({self.name} {self.version}, at {self.copy})"
        if not (self.copy / ".claude-plugin/plugin.json").is_file():
            raise PluginCopyChanged(f"SIA did not start Claude Code: cannot find {held}.")
        try:
            actual = plugin_digest(self.copy)
        except PluginCopyChanged as e:
            raise PluginCopyChanged(f"SIA did not start Claude Code: {held} was changed ({e}).") from None
        if actual != self.sha256:
            raise PluginCopyChanged(
                f"SIA did not start Claude Code: {held} was changed and differs from the registered one"
                f" (registered {self.sha256[:12]}..., actual {actual[:12]}...). "
                f"If you meant to change the skill version, that takes a Kernel change: replace the copy and update the "
                f"sha256 of {self.name} in PLUGINS in kernel/launcher.py; "
                "otherwise restore the copy (for example, check out this folder with git).")


# Every plugin copy the Kernel holds, keyed by name. Each one is verified before every launch, passed as a
# --plugin-dir, and readable (never writable) inside the sandbox.
PLUGINS = {p.name: p for p in (
    KernelPlugin("mattpocock-skills", KERNEL_CODE_DIR / "vendor/mattpocock-skills", "1.3.2",
                 "69ac3638832c3b2294a8fe5814fe926c4772db48278b7012f91e9ef7938f5f8a"),
    # Lauren Tan's skills (MIT): .claude-plugin/, skills/, agents/, docs/harness/ and LICENSE of 0.15.51,
    # without skills/statechart/scripts/test/ (that script's own test suite, which no skill reads).
    KernelPlugin("pstack", KERNEL_CODE_DIR / "vendor/pstack", "0.15.51",
                 "50f45cf5809ab6c52125e680335c583cb8be0b550f820c88042d6d401614bf96"),
)}


def verify_plugin_copies() -> None:
    """Raise PluginCopyChanged, naming the copy, when any plugin copy in PLUGINS has changed."""
    for plugin in PLUGINS.values():
        plugin.verify()

# The login config folder of gh, the GitHub command line tool (ADR-0010: v1 instances use this machine's logged-in gh and git).
# An instance's HOME is its fake home, so GH_CONFIG_DIR points at the real place; two of its files are allowed read-only.
GH_CONFIG_DIR = HOME / ".config/gh"

# The process environment is built from nothing and inherits none of the caller's variables (the caller's may hold a
# desktop app's sockets, tokens and such).
# Homebrew comes before the system folders: in the sandbox, git under /usr/bin is forwarded through xcrun, which cannot
# write its cache in the system temp folder and costs about 1.2 seconds a call (measured). /usr/local/bin is Homebrew's folder on a
# Mac with an Intel chip, and where installers such as that of Node.js put their programs.
BASE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# An instance typing python3 / python gets the Kernel's own interpreter (the Kernel runs its checks with it too): each
# time, the Kernel puts a folder holding just these two links in the instance's state folder, first on PATH.
# /usr/bin/python3 is Xcode's forwarder and fails in the sandbox; Homebrew's python3 runs but may not be the Kernel's version.
PYTHON_NAMES = ("python3", "python")
SYSTEM_PYTHON = "/usr/bin/python3"  # on Linux: what a package manager installs, all of it in folders that the sandbox shows

# ---------------------------------------------------------------- Linux (ADR-0030)

# The sandbox program is fixed to this one place, never from config or the environment: without it nothing starts;
# there is no way to run without isolation.
BWRAP = "/usr/bin/bwrap"
LINUX_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Linux's sandbox is the opposite of macOS's: nothing is visible by default; only these are mounted (read-only), plus
# this Run's workspace and the instance's own folders.
# What is not mounted is not there: the home folder, other workspaces, /run, /var (where docker's socket is).
LINUX_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
LINUX_ETC = ("ssl", "ca-certificates", "passwd", "group", "alternatives", "ld.so.cache", "localtime")
# What the sandbox_read config may not name: the system's runtime folders and where users keep logins. The home
# folder, SIA's home and their parents are checked separately.
NEVER_READ = ("/run", "/var/run", "/proc", "/sys", "/dev", "/etc", "/root",
              *(str(HOME / n) for n in (".ssh", ".config", ".claude", ".codex", ".gnupg", ".docker", ".aws", ".sia")))

# ---------------------------------------------------------------- where the programs the Kernel runs are
# One place finds each program the Kernel runs, every time it runs one (find), so an update by the program's own
# installer counts from the next launch: the path the Kernel config's "tools" names ({"claude-code": "/abs/path",
# "codex": ..., "gh": ...}; there and nowhere else), else the places its installer puts it
# (supply.Program.known; gh: BASE_PATH's directories), else the Kernel's own PATH. git is not
# named in "tools": the Kernel runs git in many places, some below this module, as plain "git" from its PATH, so a
# path in the config would not be the git that runs; find("git") reports that one (PATH only). A program
# that is not there is "not installed (looked in ...)", never a login failure. Inside the sandbox an instance gets
# exactly the file found: a read rule for it alone when it lies in a place the sandbox hides (program_files).
TOOLS = ("git", "gh")  # the Kernel's own tools, besides the agent programs (supply.PROGRAMS with a command)
_TOOL_PLAIN = {"gh": "gh (the GitHub command line)", "git": "git"}
_FROM_PATH = ("git",)  # tools the Kernel runs from its PATH: found there, never named in "tools"
_tools: dict[str, str] = {}


def tool_names() -> tuple[str, ...]:
    """What the Kernel config's "tools" may name."""
    return (*(p.name for p in supply.PROGRAMS.values() if p.command and not p.fake),
            *(t for t in TOOLS if t not in _FROM_PATH))


def checked_tools(value) -> dict[str, str]:
    """The Kernel config's "tools": {name: absolute path}. Raises ConfigError when it is wrong."""
    if value is None:
        return {}
    if isinstance(value, dict) and "git" in value:
        raise ConfigError('SIA did not start: the Kernel config\'s tools cannot name git. The Kernel runs the git it '
                          'finds on its PATH; put the one you want first on PATH, and take "git" out of "tools".')
    names = tool_names()
    if not isinstance(value, dict) or not all(n in names and isinstance(v, str) and v.startswith("/") and
                                              "\n" not in v and "\x00" not in v for n, v in value.items()):
        raise ConfigError(f'SIA did not start: the Kernel config\'s tools must name programs by absolute path, such as '
                          f'"tools": {{"gh": "/usr/local/bin/gh"}}; the names it knows are {", ".join(names)}.')
    return dict(value)


def use_tools(checked: dict[str, str]) -> None:
    _tools.clear()
    _tools.update(checked)


@dataclass(frozen=True)
class Found:
    name: str
    plain: str
    path: str | None          # absolute, where it was found (it may be a link); None when it is not installed
    looked: tuple[str, ...]   # where find looked, in order

    @property
    def real(self) -> str | None:
        """The file itself, links resolved: what an agent program runs as, and what a read rule names."""
        return os.path.realpath(self.path) if self.path else None

    def missing(self) -> str:
        return f"{self.plain} is not installed (looked in {', '.join(self.looked)})"


def find(name: str) -> Found:
    """Where the program or tool name (tool_names) is on this machine now."""
    program = supply.PROGRAMS.get(name)
    plain = program.plain if program else _TOOL_PLAIN[name]
    if name in _tools:
        path = _tools[name]
        return Found(name, plain, path if _runnable(path) else None, (path,))
    if program:
        command, known = program.command, tuple(str(HOME / k[2:]) if k.startswith("~/") else k for k in program.known)
    else:
        command = name
        known = tuple(f"{d}/{name}" for d in BASE_PATH.split(":")) if name == "gh" else ()
    path_dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d.startswith("/")]
    for place in (*known, *(f"{d.rstrip('/')}/{command}" for d in path_dirs)):
        if _runnable(place):
            return Found(name, plain, os.path.abspath(place), (*known, "PATH"))
    return Found(name, plain, None, (*known, f"PATH ({os.pathsep.join(path_dirs) or 'empty'})"))


def _runnable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def program_file(name: str) -> Path:
    """The file an agent program runs as: what find found, links resolved; where it would be when it is not installed
    (the launch then fails, and startable's unready says so before any Run)."""
    found = find(name)
    return Path(found.real or found.looked[0])


def hidden(path: str) -> bool:
    """In a place the sandbox denies reading: under READ_DENY_ROOTS on macOS; on Linux anywhere outside the system
    folders (LINUX_SYSTEM), as the sandbox there shows nothing else of the machine (bwrap_argv)."""
    if SYSTEM == "linux":
        return not any(_covers(Path(d), Path(os.path.realpath(path))) for d in LINUX_SYSTEM)
    return any(_covers(Path(root), Path(path)) for root in READ_DENY_ROOTS)


# The first bytes of a native executable: Mach-O (64- and 32-bit, either byte order), universal Mach-O, ELF.
_NATIVE = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe",
           b"\x7fELF")


def unreadable_in_sandbox(found: Found) -> str:
    """Why an instance cannot run the program find found, or "" when it can. A file in a place the sandbox hides gets
    a read rule for itself alone (program_files): enough for one native executable, such as Claude Code's native
    build, and not for a script, whose interpreter and package lie beside it where the sandbox hides them (an npm
    install in the home folder). The sandbox is not widened for it."""
    real = found.real
    if not real or not hidden(real):
        return ""
    try:
        with open(real, "rb") as f:
            native = f.read(4) in _NATIVE
    except OSError:
        native = False
    return "" if native else (f"{found.plain} is installed where the sandbox cannot read it ({found.path}, which "
                              f"runs {real}: a script whose interpreter and files are in a folder the sandbox hides)")


def program_files() -> list[str]:
    """The files the read rule PROGRAM_FILES opens: each agent program and gh that is installed in a place the sandbox
    hides (Claude Code's native installer puts its file in the home folder), and nothing else."""
    out = []
    for name in (*(p.name for p in supply.PROGRAMS.values() if p.command and not p.fake), "gh"):
        real = find(name).real
        if real and hidden(real) and real not in out:
            out.append(real)
    return out


def gh_path() -> str | None:
    """The gh an instance runs (git's credential helper; a link in its bin when it is not on BASE_PATH): where it was
    found, or the file itself when that place is hidden from the sandbox (its read rule names the file)."""
    found = find("gh")
    if not found.path:
        return None
    return found.real if hidden(found.path) or hidden(found.real) else found.path


def gitconfig() -> str:
    """The instance's git config (the Kernel writes it into the fake home each time): github.com credentials come only
    from gh's login. An empty value first clears the osxkeychain helper of the system config: measured, the helper that
    ships with /usr/bin/git is not on the keychain item's trust list, so unattended it cannot get the password (fatal:
    failed to get: 100001). With gh, git and gh share one login and nothing else needs allowing. Without gh, git in an
    instance gets no GitHub credentials."""
    gh = gh_path()
    return '[credential "https://github.com"]\n\thelper =\n' + (f"\thelper = !{gh} auth git-credential\n" if gh else "")


def version(found: Found) -> str:
    """The first line the program prints for --version, run outside the sandbox with an empty home folder of its own
    (nothing of the person's is read or written); "" when it says nothing within 20 seconds."""
    if not found.path:
        return ""
    home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-version-")))
    try:
        p = subprocess.run([found.real, "--version"], capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, env={"PATH": BASE_PATH, "HOME": str(home), "LANG": "en_US.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return ""
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return (p.stdout.strip().splitlines() or [""])[0][:120]

# ---------------------------------------------------------------- allowlists

# Read: roots denied as a whole. Besides the home folder, other users' folders, external volumes and the system temp
# folders are denied, since they may hold the user's private data too (for example other sessions' temp files).
READ_DENY_ROOTS = (
    "/Users",
    "/Volumes",
    "/private/tmp",
    "/private/var/folders",
    str(HOME),
)
# Where READ_DENY_ROOTS leaves a program, in words, for the fixes that say where to install one instead. On Linux the
# sandbox reads only what python_roots and the program rules name, so the words there are the home and temp folders.
OUTSIDE_HIDDEN = ("outside /Users (your home folder and /Users/Shared too), /Volumes and the temp folders"
                  if SYSTEM == "darwin" else "outside your home folder and the temp folders")

# Read: paths allowed inside the roots denied above. Each one says why it must be allowed and what the risk is;
# any addition or removal must update ADR-0006. (The Run folder and the instance state folder are allowed per launch,
# not listed here.)
READ_ALLOWLIST = (
    {
        "path": "PROGRAM_FILES",  # program_files() at each launch: one literal rule per file, none when none is hidden
        "kind": "literal",
        "why": "An agent program or gh installed in a place the sandbox hides cannot start without its file: Claude "
               "Code's native installer puts its one file in the home folder (~/.local/bin/claude links to it).",
        "risk": "Read-only, that one file each: the program itself, no user data. Programs installed elsewhere "
                "(Homebrew, /Applications) need no rule.",
    },
    *({
        "path": str(plugin.copy),
        "kind": "subpath",
        "why": f"Every instance uses the {plugin.name} plugin, whose skill files are in the copy the Kernel holds; "
               "without reading it no skill loads.",
        "risk": "Read-only, this one folder (the rest of the Kernel code stays unreadable). The content is a published "
                "plugin (skill text, MIT license), no user data; instances cannot change it, and the Kernel checks it "
                "before every launch.",
    } for plugin in PLUGINS.values()),
    {
        "path": str(GH_CONFIG_DIR),
        "kind": "literal",
        "keychain": True,
        "why": "gh must see its own config folder (ADR-0010: instances use this machine's logged-in gh).",
        "risk": "Only the folder itself (its file names can be listed), not the content of its other files.",
    },
    *({
        "path": str(GH_CONFIG_DIR / name),
        "kind": "literal",
        "keychain": True,
        "why": why,
        "risk": "Read-only. Measured: this file holds no token on this machine (gh's token is in the keychain, "
                "allowed separately), "
                "but its content is the user's GitHub account settings; with the keychain allowed, the instance holds "
                "the user's full GitHub login, "
                "and can act on every repository of the user's account, not only sia (accepted in ADR-0010).",
    } for name, why in (
        ("hosts.yml", "gh learns from here which GitHub account is logged in, then takes its token from the keychain; "
                      "unreadable, it reports not logged in."),
        ("config.yml", "gh's general settings (protocol, editor, aliases and such); unreadable, gh exits with an error."),
    )),
    {
        "path": str(HOME / "Library/Keychains"),
        "kind": "subpath",
        "keychain": True,
        "why": "Claude Code's login credentials are in the user's login keychain, whose files are in this folder; "
               "without it Claude Code cannot log in.",
        "risk": "An instance can use the security command to read Claude Code's own login credentials, and other "
                "keychain items that allow the security command to read them without asking; it can also list the "
                "names of all items "
                "(service and account names), which is private information outside the working folder. Read-only, "
                "no rewriting. "
                "The GitHub token of gh (and of git, which gets credentials through gh) is in the keychain too and "
                "works only through this rule; "
                "so the instance holds the user's full GitHub login (accepted in ADR-0010). Removing this rule means "
                "replacing "
                "both logins: Claude Code moves to CLAUDE_CODE_OAUTH_TOKEN (the user runs claude "
                "setup-token once, #22), GitHub moves to a narrow Kernel channel (#19).",
    },
)

# ---------------------------------------------------------------- this machine's way to the internet
# Instances may reach the internet (spec #1, "network"), but no port on this machine: services here run outside the
# sandbox, so reaching one is getting a process outside to act for the instance. The Kernel config's "network" says
# how this machine reaches the internet, and config.startable reads it into use_network before any Run:
#   {"proxy": "http://HOST:PORT"}  through an HTTP proxy. Instances get HTTPS_PROXY and HTTP_PROXY; when the proxy is
#                                  on this machine the sandbox opens its one port (NETWORK_RULE), and no other.
#   {"proxy": null}                directly. No proxy variable, and no port on this machine opens.
# The Claude login (`sia claude-login`), the login checks and the Kernel's own gh and git go the same way
# (outside_env). Nothing falls back to a built-in address. A config with a real agent program must say it; a home of
# test programs only may leave it out, which is "directly" for instances and the Kernel's environment as it is for the
# rest.
#
# How the sandbox says it (network_rules): every address of this machine is closed over IPv4, all of IPv6 is closed,
# and the proxy's port (and a program's own proxy ports, program_env) opens on 127.0.0.1. IPv6 is closed as a whole
# because an IPv6 socket can name an IPv4 address of this machine in IPv4-mapped form, and the sandbox's "localhost"
# does not match that form; its address filters take only "*" or "localhost", so the mapped form cannot be closed on
# its own. Every rule is written in the per-family forms (ip4, ip6): on macOS 26, a profile that mixes them with the
# generic form (ip, tcp, udp) stops applying the generic rule to the other family. tests/test_isolation.py probes all
# of this in the real sandbox; test_network_setting keeps the rules in the per-family forms.
# What stays open: the internet over IPv4, other machines on the local network included (the filters cannot name
# them), and DNS through the system resolver. A proxy can forward to addresses the sandbox closes; that is the proxy's
# own rule to set, and `sia doctor` says when it forwards to this machine.
NETWORK_RULE = {
    "why": "With the proxy on this machine, instances reach the internet only through it; without the port open they "
           "cannot reach the model API. IPv6 is closed: on this platform it is the way to name this machine's "
           "addresses past the loopback rule.",
    "risk": "Instances can reach any internet address through the proxy (they may reach the internet anyway), and "
            "whatever the proxy forwards to, this machine's own addresses included unless its rules refuse them. If the "
            "proxy program also serves an admin interface on the same port, instances can reach that too. Every other "
            "port on this machine stays closed, the proxy's other ports (SOCKS, admin) included. With IPv6 closed, a "
            "network with IPv6 only reaches the internet only through a proxy or the system's own translation.",
}
# The ports that SIA's page has (kernel/console.py). No instance can listen on one, so none can pose as the page while that
# is closed, to a tab that is still open or to its next link. On Linux an instance has a network of its own.
PAGE_PORTS = range(48630, 48640)
_PROXY = re.compile(r"http://(?P<host>[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?):(?P<port>[0-9]{1,5})/?")
NETWORK_HINT = ('"network": {"proxy": "http://HOST:PORT"} when this machine reaches the internet through an HTTP '
                'proxy (write its address), or "network": {"proxy": null} when it connects directly')
UNSAID = object()  # the config has no "network"


@dataclass(frozen=True)
class Proxy:
    url: str   # http://HOST:PORT, as instances and the Kernel's own programs get it
    host: str
    port: int

    @property
    def here(self) -> bool:
        """On this machine: the sandbox opens its port. A proxy elsewhere needs no rule, other addresses are open."""
        return self.host in ("127.0.0.1", "localhost")


@dataclass(frozen=True)
class Network:
    said: bool  # the Kernel config says it; False only for a home of test programs that leaves it out
    proxy: Proxy | None = None


_network = Network(said=False)


def checked_network(value=UNSAID, required: bool = True) -> Network:
    """The Kernel config's "network" (UNSAID when it has none). Raises ConfigError when it is wrong, or missing and
    required (a config with a real agent program). The value is never echoed: a proxy URL can hold a password."""
    if value is UNSAID:
        if required:
            raise ConfigError("SIA did not start: the Kernel config does not say how this machine reaches the "
                              f"internet. Add {NETWORK_HINT}.")
        return Network(said=False)
    if not isinstance(value, dict) or set(value) != {"proxy"}:
        raise ConfigError(f"SIA did not start: the Kernel config's network must be exactly {NETWORK_HINT}.")
    url = value["proxy"]
    if url is None:
        return Network(said=True)
    m = _PROXY.fullmatch(url) if isinstance(url, str) else None
    if not m or not 1 <= int(m["port"]) <= 65535:
        raise ConfigError("SIA did not start: the Kernel config's network.proxy must be http://HOST:PORT (a host name "
                          "or IPv4 address and a port from 1 to 65535; no user name, password or path), or null. "
                          f"Write {NETWORK_HINT}.")
    host, port = m["host"].lower(), int(m["port"])
    return Network(said=True, proxy=Proxy(f"http://{host}:{port}", host, port))


# ---------------------------------------------------------------- which agent programs start on Linux (ADR-0039)
# A program experimental on Linux (supply.EXPERIMENTAL) is built for it but not proven on a real Linux machine: it
# starts only where the Kernel config opts in by name. Its token rests in its instance's memory, so a command it runs
# must not be able to read that memory: kernel.yama.ptrace_scope 1 or more (Ubuntu's default; Debian's is 0).
PTRACE_RULE = "/proc/sys/kernel/yama/ptrace_scope"
PTRACE_FIX = ("Let no program read the memory of the program that started it, once, as an administrator: "
              "echo 'kernel.yama.ptrace_scope = 1' | sudo tee /etc/sysctl.d/10-ptrace.conf && sudo sysctl --system")


def _opt_in(names) -> str:
    return '"linux": {"experimental": [' + ", ".join(json.dumps(n) for n in names) + "]}"


def checked_linux(value) -> frozenset[str]:
    """The Kernel config's "linux": {"experimental": [name, ...]}, the programs experimental on Linux that a person
    opted in to; none without it. Raises ConfigError when it is wrong."""
    if value is None:
        return frozenset()
    experimental = sorted(n for n, p in supply.PROGRAMS.items() if p.linux == supply.EXPERIMENTAL)
    names = value.get("experimental") if isinstance(value, dict) and set(value) == {"experimental"} else None
    if not isinstance(names, list) or not all(isinstance(n, str) and n in experimental for n in names):
        raise ConfigError("SIA did not start: the Kernel config's linux must be exactly "
                          f"{_opt_in(experimental)}, naming only programs that are experimental on Linux.")
    return frozenset(names)


def ptrace_problem() -> str:
    """Linux: why a command an instance runs could read its program's memory here (kernel.yama.ptrace_scope missing
    or 0), or "" when it cannot."""
    try:
        scope = int(Path(PTRACE_RULE).read_text().strip())
    except (OSError, ValueError):
        return "this Linux does not say that a program cannot read the memory of the program that started it " \
               f"({PTRACE_RULE} is missing)"
    return "" if scope >= 1 else f"on this Linux a program can read the memory of the program that started it " \
                                  f"({PTRACE_RULE} is {scope}), and with it the login the Kernel handed over"


def linux_problem(programs, value) -> str:
    """Linux: why these agent programs cannot start here, in plain words, or "" when they can. value is the Kernel
    config's "linux" (checked_linux). A program that does not run on Linux is refused; one experimental there only
    with the opt-in and kernel.yama.ptrace_scope 1 or more."""
    opted = checked_linux(value)
    never = sorted(supply.program(p).plain for p in programs if supply.program(p).linux == supply.NO)
    if never:
        does = " or ".join(sorted(p.name for p in supply.PROGRAMS.values() if p.linux == supply.YES and not p.fake))
        return (f"SIA did not start: {', '.join(never)} does not run on Linux yet. Name a program that does ({does}) in its place, "
                "under agent in the Kernel config.")
    trying = sorted(p for p in programs if supply.program(p).linux == supply.EXPERIMENTAL)
    off = [p for p in trying if p not in opted]
    if off:
        return (f"SIA did not start: {', '.join(supply.program(p).plain for p in off)} on Linux is experimental: "
                "built for it but not yet proven on a real Linux machine (ADR-0039). To try it anyway, add "
                f"{_opt_in(sorted({*opted, *off}))} to the Kernel config.")
    if trying and (why := ptrace_problem()):
        return f"SIA did not start: {why}. {PTRACE_FIX}"
    return ""


def use_network(checked: Network) -> None:
    global _network
    _network = checked


def network() -> Network:
    return _network


def proxy_ports() -> tuple[str, ...]:
    """The port on this machine the sandbox opens for the proxy, as a rule writes it: none without a proxy here."""
    p = _network.proxy
    return (f"localhost:{p.port}",) if p and p.here else ()


def network_rules(program: str) -> list[str]:
    """The macOS profile's network rules for an instance of program (NETWORK_RULE): DNS through the system resolver
    and no other unix socket; this machine closed over IPv4 but for the proxy's port and program's own proxy ports;
    IPv6 closed; no listener on a port of SIA's page. Per-family forms only (see above)."""
    ports = (*proxy_ports(), *program_ports(program))
    return [
        "(deny network-outbound (remote unix-socket))",
        # The only unix socket allowed: the system name resolution service. Without it no name resolves and no network;
        # it only answers name lookups and cannot run commands or read files for the caller.
        '(allow network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))',
        '(deny network-outbound (remote ip4 "localhost:*"))',
        '(deny network-outbound (remote ip6 "*:*"))',
        *(f'(allow network-outbound (remote ip4 {q(port)}))' for port in ports),
        *(f'(deny network-bind (local {family} "*:{port}"))' for port in PAGE_PORTS for family in ("ip4", "ip6")),
    ]


def outside_env(env: dict | None = None) -> dict[str, str]:
    """The environment for a program the Kernel runs outside the sandbox that goes to the internet (the Claude login,
    gh, git): env (the Kernel's own by default) with its proxy variables replaced by the configured proxy, or removed
    without one. Unchanged while the config does not say (a home of test programs)."""
    env = dict(os.environ if env is None else env)
    if not _network.said:
        return env
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        env.pop(name, None)
    if _network.proxy:
        env.update(HTTPS_PROXY=_network.proxy.url, HTTP_PROXY=_network.proxy.url)
    return env

# The Kernel config program_env: extra proxy variables per agent program (checked by checked_program_env, kept by
# use_program_env).
# Only proxy variables, whose values may only point at a port on this machine; the ports named are allowed for that
# program's instances. Instances cannot change it.
PROXY_NAMES = ("https_proxy", "http_proxy", "all_proxy", "no_proxy", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY")
_LOCAL_PROXY = re.compile(r"(?:http|socks5h?)://(?:127\.0\.0\.1|localhost):(\d{2,5})")
_NO_PROXY = re.compile(r"[A-Za-z0-9.:,*_-]{1,200}")
_program_env: dict = {}


def checked_program_env(value) -> dict:
    """The Kernel config program_env: {"codex": {"all_proxy": "socks5://127.0.0.1:PORT", ...}}. Raises ConfigError when wrong."""
    if value is None:
        return {}
    hint = "must look like {\"codex\": {\"https_proxy\": \"http://127.0.0.1:PORT\", \"all_proxy\": \"socks5://127.0.0.1:PORT\"}}"
    if not isinstance(value, dict) or not all(isinstance(v, dict) for v in value.values()):
        raise ConfigError(f"SIA did not start: program_env in the Kernel config {hint}.")
    for program, env in value.items():
        if program not in ("claude-code", "codex"):
            raise ConfigError(f"SIA did not start: program_env in the Kernel config names an unknown program {program!r}; "
                              "only claude-code and codex are known.")
        for name, text in env.items():
            if name not in PROXY_NAMES:
                raise ConfigError(f"SIA did not start: program_env in the Kernel config may only set the proxy variables "
                                  f"{list(PROXY_NAMES[:4])} (any case), "
                                  f"not {name!r}.")
            pattern = _NO_PROXY if name.lower() == "no_proxy" else _LOCAL_PROXY
            if not isinstance(text, str) or not pattern.fullmatch(text):
                raise ConfigError(f"SIA did not start: program_env in the Kernel config sets {name} of {program} to {text!r}; it {hint}.")
    return {program: dict(env) for program, env in value.items()}


def use_program_env(checked: dict) -> None:
    _program_env.clear()
    _program_env.update(checked)


def program_env(program: str) -> dict:
    return dict(_program_env.get(program, {}))


def program_ports(program: str) -> tuple[str, ...]:
    """The ports on this machine this program's proxy variables point at (as localhost:PORT in the sandbox rules)."""
    found = (_LOCAL_PROXY.fullmatch(v) for k, v in _program_env.get(program, {}).items() if k.lower() != "no_proxy")
    return tuple(sorted({f"localhost:{m.group(1)}" for m in found if m}))

# System services (mach / XPC): all denied by default, only the ones below allowed (Order #24). System services run outside
# the sandbox and can read and write the data they manage for the caller (contacts, calendars, photos, location,
# clipboard, preferences) or start other apps; allowed by default, an instance could go through them. The list is the
# smallest set found by measurement: from all denied, run a Claude Code login and a small task, gh, git (credentials via
# gh), python3 and common zsh commands, and put back each service only when something broke (ADR-0006, #24).
# Any addition or removal must update ADR-0006 and rerun tests/test_isolation.py.
MACH_SERVICES_ALLOWLIST = (
    {
        "name": "com.apple.SecurityServer",
        "keychain": True,
        "why": "The keychain service. Claude Code takes its login credentials from the keychain, gh (and git, which "
               "gets credentials through gh) takes its "
               "GitHub token from it; denied, Claude Code reports not logged in and gh reports HTTP 401.",
        "risk": "The same thing as the keychain folder read rule (accepted in ADR-0010): an instance can read items "
                "that allow reading without asking, "
                "list item names, and may add, change or remove items through this service (not measured; tests do "
                "not touch the real keychain).",
    },
    {
        "name": "com.apple.trustd.agent",
        "why": "The certificate check service. gh checks HTTPS certificates with it; denied, gh reports "
               "x509: OSStatus -26276 and cannot reach GitHub.",
        "risk": "It only judges certificate trust; it does not handle user data.",
    },
)

# ---------------------------------------------------------------- one launch (Launch)

# What an agent program may need beyond the base sandbox above. A program's Launch only names entries of these two
# tables; their rules are written here, from these fields, never from the program. Adding or changing an entry is a
# change to what instances may reach: say why and what it risks, and update ADR-0006 / ADR-0017.


@dataclass(frozen=True)
class Grant:
    why: str
    risk: str
    services: tuple[str, ...] = ()     # system services (mach) it may look up
    preferences: tuple[str, ...] = ()  # the only preference domains it may read; with any, every write is denied


GRANTS = {
    "codex-preferences": Grant(
        why="Codex reads its managed settings (com.openai.codex) through the preferences service when it starts, and "
            "refuses to start without them (\"Failed to synchronize managed preferences\"; allowing only "
            "cfprefsd.daemon is not enough, measured).",
        risk="It reads Codex's own domain and the global one (language, region and similar); it can write no "
             "preference at all, and other apps' domains stay unreadable (measured). Not the opening #24 closed: "
             "writes are refused, reads are limited to two domains (ADR-0017).",
        services=("com.apple.cfprefsd.agent", "com.apple.cfprefsd.daemon"),
        preferences=("com.openai.codex", "kCFPreferencesAnyApplication")),
    "security-server": Grant(
        why="Codex 0.171 and later has the system security service check certificates when it reaches its own "
            "service through the proxy; blocked, it fails with \"workspace routing discovery failed\" (measured "
            "2026-12-11: this one service is enough).",
        risk="The keychain files stay unreadable; a keychain item asked for through this service is still guarded "
             "by the item's own access list.",
        services=("com.apple.SecurityServer",)),
}


@dataclass(frozen=True)
class Secret:
    """A credential a program needs. The Kernel holds it and hands it over in the one way written here, and only to
    the program family it belongs to (Instance.program)."""
    family: str
    why: str
    risk: str
    pipe: str = ""               # the Kernel's own login token, written into a pipe: the variable naming its read end
    login: str = ""              # the program's login file in its own login directory (Instance.login_dir) ...
    locks: tuple[str, ...] = ()  # ... and its lock files there: linked into `at` under the home, readable and writable
    at: str = ""
    tree: bool = False         # the whole login directory is the program's own state: readable and writable as a folder,
                               # nothing linked into the home (a program that keeps its login, sessions and caches together)


SECRETS = {
    "claude-token": Secret(
        family="claude-code",
        why="Claude Code's long-lived login that the person stored with `sia claude-login` (#22, "
            "kernel/claude_login.py). With it, instances do not read the keychain.",
        risk="The token goes into a pipe whose read end only the program gets: it is never in the environment, and "
             "the commands the program runs inherit only stdin and stdout, not the pipe.",
        pipe="CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"),
    "codex-login": Secret(
        family="codex",
        why="SIA's own Codex login (codex-login/ in the SIA home, ADR-0017). Codex writes a refreshed login back; "
            "a login it cannot write back gets revoked by the server (measured, #95).",
        risk="The instance can read, rewrite or break SIA's Codex login, never the person's own ~/.codex; the other "
             "files of the login directory stay unwritable. A refresh Codex writes as a file of its own is saved back "
             "after the call (adopt_login).",
        login="auth.json", locks=("auth.json.lock", "auth.lock"), at=".codex"),
    "mcode-data": Secret(
        family="mcode",
        why="SIA's own MiniMax Code data directory (the Kernel config's mcode.data_dir): its login, which it refreshes "
            "there, and the sessions, caches and logs it keeps beside it. The directory cannot be split.",
        risk="The instance can read, rewrite or break SIA's MiniMax Code login, never the person's own ~/.minimax. What "
             "it writes stays in that one folder; a login it broke is found before the next Run (agents.mcode_problem) "
             "and a person runs `sia mcode-login` again.",
        tree=True),
}


@dataclass(frozen=True)
class Launch:
    """One start of a program in the sandbox, as data. An agent program's adapter builds it (kernel/agents.py,
    Adapter.launch); the Kernel runs it (kernel/sandbox_run.py). A process that is no agent program is PLAIN.

    The adapters are Kernel code, so a Launch and its argv are trusted: the checks here and in _checked guard against
    a mistake in an adapter, not against an instance. What an instance can reach is the sandbox's business."""
    argv: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()    # added to the base environment
    grants: tuple[str, ...] = ()             # names in GRANTS
    secret: str = ""                         # a name in SECRETS
    relay: bool = False                      # the program reaches its model through the Kernel's gateway (ADR-0030)
    files: tuple[tuple[str, str], ...] = ()  # written into the fresh home: (path under the home, text)
    executable: tuple[str, ...] = ()  # paths from files, made executable (0755) after writing
    keep: tuple[str, ...] = ()               # a resumed session's files under the home, kept when it is cleared
    agent: bool = False                      # an agent call (calls.call sets it): its environment carries AGENT_MARK
    # Linux: the program reaches the hosts of its supply.Program.egress through the Kernel's egress relay (ADR-0039):
    # its argv starts with the boot that joins EGRESS_PORT in the sandbox to EGRESS_SOCKET (agents.EGRESS_BOOT)
    egress: bool = False
    # Linux: the hosts a person named for the packages of the project it works for (projects.packages, ADR-0047), through
    # the same relay and behind the same boot (agents.with_packages)
    packages: tuple[str, ...] = ()
    stdin: str | None = None                 # written to the program's standard input (a prompt too long for argv)
    # The port the model gateway boot listens on inside the sandbox (ADR-0030, ADR-0042). OpenCode keeps GATEWAY_PORT.
    # A cursor or antigravity launch names the port cursor_port picks for this instance, so two calls of one Run listen apart.
    port: int = 8765  # GATEWAY_PORT: OpenCode, and every launch that does not name its own

    def __post_init__(self) -> None:
        unknown = [g for g in self.grants if g not in GRANTS] + [s for s in (self.secret,) if s and s not in SECRETS]
        if unknown:
            raise ValueError(f"not in launcher.GRANTS or launcher.SECRETS: {unknown}")
        for rel in (*(rel for rel, _ in self.files), *self.keep, *self.executable):  # "" and "." have no parts: the whole home
            if not Path(rel).parts or Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError(f"files and kept files are paths under the instance's home: {rel!r}")
        unmarked = [rel for rel in self.executable if rel not in {path for path, _ in self.files}]
        if unmarked:
            raise ValueError(f"only a file the launch writes can be executable: {unmarked}")


PLAIN = Launch(())


def _login(launch: Launch) -> Secret | None:
    """The secret of this launch when it hands over a login directory: the files it links from the instance's
    login directory, or the whole directory."""
    secret = SECRETS.get(launch.secret)
    return secret if secret and (secret.login or secret.tree) else None


# The variables a launch may add to the base environment, by program family: exactly these names, nothing else.
LAUNCH_ENV = {"codex": ("CODEX_HOME",),  # Codex's home is the .codex of its fake home
              "mcode": ("MINIMAX_DATA_DIR",),  # MiniMax Code's own data directory (mcode.data_dir in the Kernel config)
              "cursor": ("GROK_HOME",),  # the instance's own .grok: its config, sessions and background service
              # where Antigravity finds its model, the key that is none, and no new version of itself in the middle of the work
              "antigravity": ("GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL", "AGY_CLI_DISABLE_AUTO_UPDATE")}
# In the environment of every agent call (Launch.agent), never of a check the Kernel runs itself: bin/test reads it to
# refuse a whole-suite run, which outlasts one call. It saves a call's time; it is no safety limit.
AGENT_MARK = "SIA_AGENT"


def _checked(inst: Instance, launch: Launch) -> None:
    """A launch against the program family it starts (Instance.program): the variables it adds are in LAUNCH_ENV for
    that family, compared exactly; its secret belongs to that family (Secret.family); a way out only on Linux, to its own
    hosts only for a family that has any (supply.Program.egress)."""
    extra = [name for name, _ in launch.env if name not in LAUNCH_ENV.get(inst.program, ())]
    if extra:
        raise ValueError(f"a launch of {inst.program} may not add {extra} to the environment (launcher.LAUNCH_ENV)")
    if launch.secret and SECRETS[launch.secret].family != inst.program:
        raise ValueError(f"{launch.secret} is {SECRETS[launch.secret].family}'s secret, not {inst.program}'s")
    if launch.egress and (SYSTEM != "linux" or not supply.program(inst.program).egress):
        raise ValueError(f"a launch of {inst.program} has no way out of the sandbox here (supply.Program.egress, Linux)")
    if launch.packages and SYSTEM != "linux":
        raise ValueError("only the Linux sandbox has a way out for packages (projects.packages)")


def ancestors(p: Path) -> list[str]:
    out = []
    for a in [p, *p.parents]:
        out.append(str(a))
    return out


# ---------------------------------------------------------------- sandbox rules


@dataclass(frozen=True)
class Instance:
    role: str
    attempt_dir: Path  # holds impl/ and review/
    state_dir: Path    # the instance's fake home and temp folder live here; the Kernel makes it new each time
    # The supplier family whose program runs here (supply.program(name).family). Only a key into the Kernel's own
    # per-program tables (program_env, plan readings): what the program needs comes in its Launch.
    program: str = "claude-code"
    login_dir: Path | None = None    # the program's own login directory, when its Launch hands one over
    # Whether the keychain is read (#22). False when the Kernel stores Claude Code's own long-lived login: the keychain
    # folder, the keychain service and gh's login config are not allowed (every rule marked "keychain" is dropped), so
    # the instance has no GitHub login either.
    keychain: bool = True
    # Linux: the read-only folders listed in the Kernel config sandbox_read (build tools, Node). Ignored on macOS.
    read: tuple[Path, ...] = ()
    # Which Station of the Line this call is at (empty without one): used only to pick the model by the Kernel config
    # models.stations.
    station: str = ""

    @property
    def write_zone(self) -> Path:
        if self.role == ORCHESTRATOR:
            return self.home
        return self.attempt_dir / ("impl" if self.role == "implementer" else "review")

    @property
    def home(self) -> Path:
        return self.state_dir / "home"

    @property
    def tmp(self) -> Path:
        return self.state_dir / "tmp"

    @property
    def bin(self) -> Path:
        return self.state_dir / "bin"


def q(s: str) -> str:
    # An SBPL string literal is compatible with a JSON string (quotes and backslashes escaped), but not with JSON's \u
    # escapes: a rule naming a path with a letter outside ASCII then matches nothing, so such letters go in as they are.
    return json.dumps(s, ensure_ascii=False)


def claude_binary() -> Path:
    return program_file("claude-code")


def _check_layout(inst: Instance, protected: tuple[Path, ...], launch: Launch = PLAIN) -> None:
    if inst.role not in (*ROLES, ORCHESTRATOR, TRIAGE, KEEPER):
        raise ValueError(f"Unknown role: {inst.role}")
    _checked(inst, launch)
    for p in (inst.attempt_dir, inst.state_dir):
        if not p.is_absolute() or p != Path(os.path.realpath(p)):
            raise ValueError(f"The path must be a resolved absolute path: {p}")
    login = _login(launch)
    if login:
        if inst.login_dir is None or not inst.login_dir.is_absolute() \
                or inst.login_dir != Path(os.path.realpath(inst.login_dir)):
            raise ValueError(f"An instance that links login files needs a login folder with a resolved absolute path: {inst.login_dir}")
    for allowed in (inst.attempt_dir, inst.state_dir, *((inst.login_dir,) if login else ())):
        for prot in (KERNEL_CODE_DIR, *protected):
            if allowed == prot or prot in allowed.parents or allowed in prot.parents:
                raise ValueError(f"The allowed path {allowed} overlaps the Kernel location {prot}")


# No terminal of this machine opens in the sandbox: not a person's windows, not the terminal SIA was started from or signs
# in through, not a serial line. Whoever opens a terminal gets what is typed there, can put text on its screen and can
# change its settings, and macOS lets every program of the same person open it. A program in the sandbox cannot make a
# terminal of its own either (/dev/ptmx), so no rule has to tell its own from another's. Both sandboxes have this rule
# (build_profile, kernel_box.box_profile); it comes after their allowances, so it wins.
NO_TERMINALS = '(deny file-read* file-write* file-ioctl (regex #"^/dev/(tty|pty|cu[.]|uart[.]|ptmx$|console$)"))'

# Nothing is mounted or unmounted in the sandbox. A mount asks for no right to write: whoever owns a folder may cover it, so
# without this rule an instance could hide the Kernel store under another file system, or unmount a person's disk.
NO_MOUNTS = "(deny file-mount file-mount-update file-unmount)"


def build_profile(inst: Instance, protected: tuple[Path, ...] = (), launch: Launch = PLAIN) -> str:
    """Build the SBPL sandbox rules for this instance. protected: the Kernel storage places the caller names, used only
    for the overlap check. launch: what this launch also needs (names in GRANTS, SECRETS); PLAIN for a process that
    is not an agent program."""
    _check_layout(inst, protected, launch)
    rd = []
    for entry in READ_ALLOWLIST:
        if entry.get("keychain") and not inst.keychain:
            continue
        paths = program_files() if entry["path"] == "PROGRAM_FILES" else [entry["path"]]
        rd += [f'({entry["kind"]} {q(path)})' for path in paths]
    # The parents of the Run folder, the state folder and the home folder get only "metadata" (seeing they exist,
    # walking down the path), not listing or reading. The working folder is under the home folder; without this rule
    # it cannot be reached.
    # Risk: the instance can confirm these parent folders exist and see their permissions and times, not what is in them.
    metadata_paths = sorted(
        set(ancestors(inst.attempt_dir) + ancestors(inst.state_dir) + ancestors(HOME)
            + (ancestors(inst.login_dir) if _login(launch) else []))
    )
    fixed = fixed_settings(inst)
    lines = [
        "(version 1)",
        "(allow default)",
        # ---- read
        "(deny file-read* " + " ".join(f"(subpath {q(r)})" for r in READ_DENY_ROOTS) + ")",
        # Cursor's file tools never write a few folders of the machine, one of them in /tmp, and look up where each one is first. When
        # that is forbidden (EPERM) they refuse every write (measured 2026-12-25 on cursor-agent 2.0.21), so an instance had to change
        # each file through its shell. A folder that is not there is no problem for them. This stays a deny, with another error, and
        # opens nothing. It stands before the next rule, which lets a home below /tmp be reached.
        *(['(deny file-read-metadata (with errno ENOENT) (literal "/private/tmp"))']
          if launch.relay and inst.program == "cursor" else []),
        "(allow file-read-metadata " + " ".join(f"(literal {q(p)})" for p in metadata_paths) + ")",
        "(allow file-read* " + " ".join(rd) + ")",
        f"(allow file-read* (subpath {q(str(inst.attempt_dir))}) (subpath {q(str(inst.state_dir))}))",
        # ---- write
        "(deny file-write*)",
        f"(allow file-write* (subpath {q(str(inst.write_zone))}) (subpath {q(str(inst.state_dir))}))",
        *([f"(deny file-write* {' '.join(f'(literal {q(str(p))})' for p in fixed)})"] if fixed else []),
        # Writing is allowed on a few device files: commands need them to drop output into /dev/null and pass pipes
        # through /dev/fd; they are not storage, and nothing written to them stays.
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper")'
        ' (regex #"^/dev/fd/"))',
        NO_TERMINALS,
        NO_MOUNTS,
        # ---- close the ways to make a process outside the sandbox act for it
        "(deny appleevent-send)",
        "(deny lsopen)",
        # System services are denied by default; only MACH_SERVICES_ALLOWLIST is allowed (clipboard, contacts, calendars,
        # photos, reminders, location, starting apps, preferences and such services are all denied).
        "(deny mach-lookup)",
        *(f'(allow mach-lookup (global-name {q(m["name"])}))' for m in MACH_SERVICES_ALLOWLIST
          if inst.keychain or not m.get("keychain")),
        # Signals go only to processes in the same sandbox (this instance and its descendants, new sessions included).
        # Otherwise a `pkill python` could kill the Kernel's supervisor (with its time limits and timeouts) or the user's
        # other programs (#24 measured that it can). The Kernel ending an instance from outside the sandbox is not bound
        # by this. Another instance is another sandbox even with the same rule text, so signals cannot reach it.
        # Risk of allowing the same sandbox: an instance's descendants can end each other, which affects only that instance.
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        *network_rules(inst.program),
        *_launch_rules(inst, launch),
    ]
    return "\n".join(lines) + "\n"


def fixed_settings(inst: Instance) -> list[Path]:
    """What an instance of a role with a shorter tool list (TOOLS_BY_ROLE) may not write: its home, the home's .claude
    folder and the settings files (SETTINGS_FILES). The home and the folder only as themselves (not moved away), not
    what is in them: Claude Code writes its session there. macOS writes it as rules (build_profile); Linux as mounts
    (bwrap_argv): the home and the folder are mount points, which cannot be renamed or removed, and each file is
    mounted read-only over itself (ADR-0039)."""
    if inst.role not in TOOLS_BY_ROLE:
        return []
    return [inst.home, inst.home / ".claude", *(inst.home / rel for rel in SETTINGS_FILES)]


# The model gateway of a launch that relays (Launch.relay, ADR-0030): the port its boot listens on inside the sandbox and the socket in the
# instance's state folder that the Kernel serves for the length of the call. Each is defined here alone: the rules below and the boot use them.
# OpenCode always listens on GATEWAY_PORT. A cursor or antigravity launch listens on the port cursor_port picks from the instance's state
# folder, which is different for every call of one Run, so two such calls on macOS do not share one port of this machine (ADR-0042).
GATEWAY_PORT = 8765
GATEWAY_SOCKET = "model.sock"
# The high ports such a call may listen on. The port is only calculated: nothing here binds a socket or holds a descriptor.
CURSOR_PORTS = range(20000, 50000)


def cursor_port(state_dir: Path) -> int:
    """The port the gateway boot of this cursor or antigravity instance listens on, worked out from its state folder and nothing else.

    One Run gives every call its own state folder, so two such calls of one Run get two ports and never meet on
    macOS, where the sandbox shares the machine's ports (ADR-0042). The same folder always gives the same port, so a
    call relaunched from its own state keeps the port its config and its rules already name. Nothing is bound."""
    n = int.from_bytes(hashlib.sha256(os.fsencode(state_dir)).digest()[:8], "big")
    return CURSOR_PORTS[n % len(CURSOR_PORTS)]


def _launch_rules(inst: Instance, launch: Launch) -> list[str]:
    """The rules of what this launch names: its login files (readable and writable: a refreshed login must be written
    back, or the server revokes it, #95), then its grants in GRANTS order, and the model gateway when it relays."""
    login = _login(launch)
    files = (login.login, *login.locks) if login and not login.tree else ()
    grants = [g for name, g in GRANTS.items() if name in launch.grants]
    domains = [d for g in grants for d in g.preferences]
    port, socket = f"localhost:{launch.port}", q(str(inst.state_dir / GATEWAY_SOCKET))
    return [
        *([f"(allow file-read* file-write* (subpath {q(str(inst.login_dir))}))"] if login and login.tree else []),
        *([f"(allow file-read* file-write* {' '.join(f'(literal {q(str(inst.login_dir / n))})' for n in files)})"]
          if files else []),
        *(f"(allow mach-lookup {' '.join(f'(global-name {q(m)})' for m in g.services)})" for g in grants if g.services),
        *(["(deny user-preference-write)", "(deny user-preference-read)",
           "(allow user-preference-read " + " ".join(f"(preference-domain {q(d)})" for d in domains) + ")"]
          if domains else []),
        # The model gateway (Launch.relay; ADR-0030, ADR-0042). Why: on macOS the sandbox closes every port of this machine and every unix
        # socket but the name resolver's, so a relaying program cannot reach the gateway's port or this call's socket without these two rules
        # (measured 2026-12-16: the profile of a relay launch held the four deny lines and neither allow).
        # Risk: for the length of the call the instance can reach whatever listens on this launch's one port of the machine (Launch.port), and
        # this one socket, which is the Kernel's gateway for this call: it puts in the model key itself and never hands it over. Every other
        # port and socket stay closed.
        *([f"(allow network-outbound (remote ip4 {q(port)}))",
           f"(allow network-outbound (remote unix-socket (path-literal {socket})))"] if launch.relay else []),
        # Cursor's background service (measured 2026-12-16; a relay launch of cursor alone). Why: -p starts a service in the
        # instance's own GROK_HOME that listens on a unix socket there (agent-host/daemon-<pid>.sock), and the pager process
        # connects to it; closed, the call fails after 60 seconds with no result line. Risk: for the length of the call the
        # instance can connect to unix sockets inside this one folder of its own state directory, which it can write already.
        *([f"(allow network-outbound (remote unix-socket (subpath {q(str(inst.home / '.grok' / 'agent-host'))})))"]
          if launch.relay and inst.program == "cursor" else []),
    ]


def _covers(a: Path, b: Path) -> bool:
    return a == b or a in b.parents


def checked_read(value, sia_home: Path) -> tuple[Path, ...]:
    """The Kernel config sandbox_read: folders or files a Linux instance may also read. Raises ConfigError when wrong."""
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ConfigError("SIA did not start: sandbox_read in the Kernel config must be a list of absolute paths, "
                          "for example [\"/opt/node\"].")
    out = []
    for text in value:
        p = Path(text)
        if not p.is_absolute() or str(p) != text or os.path.realpath(p) != text or not p.exists():
            raise ConfigError(f"SIA did not start: {text} in sandbox_read in the Kernel config must be an existing, "
                              "normalized absolute path"
                              " (no symlinks on the way, no ..).")
        home_like = any(_covers(p, Path(x)) for x in (HOME, sia_home, KERNEL_CODE_DIR))
        if home_like or _covers(sia_home, p) or any(_covers(Path(x), p) or _covers(p, Path(x)) for x in NEVER_READ):
            raise ConfigError(f"SIA did not start: sandbox_read in the Kernel config may not name {text}: it is (or holds) "
                              "a home folder, "
                              "SIA's home, or a login or system runtime place, which the sandbox never shows.")
        out.append(p)
    return tuple(out)


def python() -> str:
    """The Kernel's own Python by a path that the sandbox shows: the Workflow, the checks and the programs' helpers run on it there.
    `python3` is often a link in a home folder, or in a virtual environment there, to one that is installed elsewhere, and in the
    sandbox the link is not there. So it is the file itself: what runs there needs no packages but Python's own. On macOS a link
    that is shown stays, because Homebrew takes the folder behind its own link away with an update."""
    return os.path.realpath(sys.executable) if SYSTEM == "linux" or hidden(sys.executable) else sys.executable


def python_roots() -> list[Path]:
    """The folders to mount in the sandbox when the Kernel's own Python is installed outside the system folders."""
    out = []
    for text in (sys.prefix, sys.base_prefix):
        p = Path(os.path.realpath(text))
        if any(_covers(Path(x), p) for x in LINUX_SYSTEM) or p in out:
            continue
        if any(_covers(p, x) for x in (HOME, KERNEL_CODE_DIR)):
            raise ConfigError(f"SIA did not start: the Python it uses is installed at {p}; showing that in the "
                              "sandbox would show your home folder or SIA's own code too. "
                              "Run SIA with the system python3.")
        out.append(p)
    return out


# bubblewrap 0.8 added --disable-userns: nothing in the sandbox can then make a user namespace of its own, which would
# put more of the kernel within an agent's reach. It needs --unshare-user said outright (--unshare-all only tries it).
DISABLE_USERNS_SINCE = (0, 8)
_bwrap_versions: dict[str, tuple[int, int] | None] = {}


def bwrap_version() -> tuple[int, int] | None:
    """BWRAP's version as (major, minor), from `bwrap --version`; None when it does not say. Asked once per path."""
    if BWRAP not in _bwrap_versions:
        try:
            said = subprocess.run([BWRAP, "--version"], capture_output=True, text=True, timeout=10,
                                  stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.SubprocessError):
            return None  # not installed yet: asked again next time
        m = re.search(r"bubblewrap (\d+)\.(\d+)", said)
        _bwrap_versions[BWRAP] = (int(m[1]), int(m[2])) if m else None
    return _bwrap_versions[BWRAP]


def userns_disabled() -> bool:
    """The sandbox stops agents from making user namespaces (bubblewrap 0.8 or newer)."""
    found = bwrap_version()
    return bool(found) and found >= DISABLE_USERNS_SINCE


def bwrap_base(tmp: Path, system: tuple[str, ...] = LINUX_SYSTEM, etc: tuple[str, ...] = LINUX_ETC) -> list[str]:
    """The half every Linux sandbox shares: nothing shared with the machine (network and process ids included), no
    user namespaces of its own where bubblewrap can stop them, read-only system folders, and the folder tmp as /tmp
    (an instance's own, on disk: a tmpfs would let one agent fill the machine's memory)."""
    args = ["--unshare-all", *(("--unshare-user", "--disable-userns") if userns_disabled() else ()),
            "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--proc", "/proc", "--dev", "/dev", "--bind", str(tmp), "/tmp"]
    for d in system:
        if os.path.islink(d):
            args += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            args += ["--ro-bind", d, d]
    for name in etc:
        if os.path.exists(f"/etc/{name}"):
            args += ["--ro-bind", f"/etc/{name}", f"/etc/{name}"]
    return args


# Every command in a Linux sandbox starts behind this boot: no core dump, ever (ADR-0039). A program's memory holds
# the login the Kernel handed it, and a command it runs is the same user: it could raise the soft core limit, signal
# the program, and find the core file in the folders it may read. The hard limit 0 can only be raised again with a
# privilege the sandbox drops. The program itself cannot be made non-dumpable from outside: prctl(PR_SET_DUMPABLE)
# is reset when a program starts, so the hard core limit and Yama's ptrace rule (ptrace_problem) are the defence.
# Python ignores SIGPIPE and SIGXFSZ; the command gets them back at their defaults, as bwrap would give them.
NO_CORE_BOOT = (
    "import os, resource, signal, sys\n"
    "resource.setrlimit(resource.RLIMIT_CORE, (0, 0))\n"
    "for s in (signal.SIGPIPE, signal.SIGXFSZ):\n"
    "    signal.signal(s, signal.SIG_DFL)\n"
    "try:\n"
    "    os.execvp(sys.argv[1], sys.argv[1:])\n"
    "except OSError as e:\n"
    "    sys.stderr.write(f'execvp {sys.argv[1]}: {e.strerror}\\n')\n"
    "    sys.exit(1)\n"
)


def no_core(argv: list[str]) -> list[str]:
    """argv behind NO_CORE_BOOT, run by the Kernel's own Python (visible in every sandbox: python_roots)."""
    return [python(), "-I", "-S", "-c", NO_CORE_BOOT, *argv]


def require_bwrap() -> None:
    if not os.access(BWRAP, os.X_OK):
        raise ConfigError(f"SIA did not start: cannot find the sandbox program {BWRAP}. SIA runs AI only in the sandbox; "
                          "install bubblewrap first.")


def bwrap_argv(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (), cwd: Path | None = None,
               launch: Launch = PLAIN) -> list[str]:
    """Linux: this instance's bwrap command. Mounts go in order: the read-only workspace first, the writable areas after,
    or the writable ones would be covered read-only.
    A launch's grants are macOS rules: on Linux nothing more is mounted for any program."""
    _check_layout(inst, protected, launch)
    require_bwrap()
    args = bwrap_base(inst.tmp)
    # An agent program installed outside the system folders (program_files: Claude Code's native build in the home
    # folder), that one file read-only, as macOS's PROGRAM_FILES rule reads it; only for a command that runs it
    started = [p for p in program_files() if p in argv]
    for p in (*python_roots(), *(plugin.copy for plugin in PLUGINS.values()), *inst.read, *started):
        args += ["--ro-bind", str(p), str(p)]
    args += ["--ro-bind", str(inst.attempt_dir), str(inst.attempt_dir),
             "--bind", str(inst.state_dir), str(inst.state_dir)]
    if fixed := fixed_settings(inst):
        home, folder, *files = fixed
        args += ["--bind", str(home), str(home), "--bind", str(folder), str(folder)]
        for f in files:
            args += ["--ro-bind", str(f), str(f)]
    if not _covers(inst.state_dir, inst.write_zone):
        if inst.write_zone.is_symlink():
            raise ValueError(f"The write area is a symlink: {inst.write_zone}")
        args += ["--bind", str(inst.write_zone), str(inst.write_zone)]
    return [BWRAP, *args, "--chdir", str(cwd or inst.write_zone), "--", *no_core(argv)]


def _linux_env(inst: Instance, launch: Launch) -> dict[str, str]:
    """The Linux environment: no proxy (there is no network in the sandbox), no gh login. A launch with a way out (Launch.egress,
    Launch.packages) gets the boot's port in its own sandbox as its proxy. One to its program's own hosts also gets what macOS
    gives every instance of that program: its own temp folder, no self-update, no traffic it does not need (which the relay
    would refuse anyway). Yarn 2 and newer read no proxy variable but their own."""
    tools = [str(d) for p in inst.read for d in ((p,) if p.name == "bin" else (p / "bin",)) if d.is_dir()]
    way_out = f"http://127.0.0.1:{EGRESS_PORT}"
    return _added({
        "HOME": str(inst.home),
        "TMPDIR": str(inst.tmp) + "/",
        "PATH": ":".join([str(inst.bin), *tools, LINUX_PATH]),
        "USER": os.environ.get("USER", HOME.name),
        "LOGNAME": os.environ.get("USER", HOME.name),
        "SHELL": "/bin/bash",
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        **({"HTTPS_PROXY": way_out, "HTTP_PROXY": way_out, "NO_PROXY": "localhost,127.0.0.1,::1"}
           if launch.egress or launch.packages else {}),
        **({"YARN_HTTPS_PROXY": way_out, "YARN_HTTP_PROXY": way_out} if launch.packages else {}),
        **({"CLAUDE_CODE_TMPDIR": str(inst.tmp), "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"} if launch.egress else {}),
    }, inst, launch)


def _added(base: dict[str, str], inst: Instance, launch: Launch) -> dict[str, str]:
    """The base environment, then what the launch adds (only the names LAUNCH_ENV allows its program, none of which
    is a base variable), then the Kernel config's program_env for this program (macOS only: it names proxy ports the
    macOS sandbox opens, and the Linux sandbox's one way out is the egress relay); AGENT_MARK for an agent call."""
    _checked(inst, launch)
    own = program_env(inst.program) if SYSTEM != "linux" else {}
    return {**base, **dict(launch.env), **own, **({AGENT_MARK: "1"} if launch.agent else {})}


def build_env(inst: Instance, launch: Launch = PLAIN) -> dict[str, str]:
    """The base environment, then what the launch adds, then the Kernel config's program_env for this program."""
    if SYSTEM == "linux":
        return _linux_env(inst, launch)
    return _added({
        "HOME": str(inst.home),
        "TMPDIR": str(inst.tmp) + "/",
        # By default Claude Code puts temp files such as command output in the shared /tmp/claude-<uid> (other sessions
        # use it too; unreadable in the sandbox); move them to the instance's own temp folder.
        "CLAUDE_CODE_TMPDIR": str(inst.tmp),
        # So does zsh with every here document: without this, `python3 - <<X` fails, and so does each command that Cursor
        # wraps in one of its own.
        "TMPPREFIX": str(inst.tmp / "zsh"),
        "PATH": f"{inst.bin}:{BASE_PATH}",
        "USER": os.environ.get("USER", HOME.name),
        "LOGNAME": os.environ.get("USER", HOME.name),
        "SHELL": "/bin/zsh",
        "LANG": "en_US.UTF-8",
        # CLAUDE_CONFIG_DIR is left unset on purpose: the instance's own config folder is the .claude in its fake home
        # (each instance has its own HOME). Measured: with CLAUDE_CONFIG_DIR set, Claude Code looks for a login item of
        # another name in the keychain, ends with loggedIn: false and cannot log in (ADR-0006, Order #23).
        # gh: reads the real login config (allowed read-only), with no update checks and no prompts (it cannot and should
        # not write there).
        **({"GH_CONFIG_DIR": str(GH_CONFIG_DIR)} if inst.keychain else {}),
        "GH_NO_UPDATE_NOTIFIER": "1",
        "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1",
        "GH_PROMPT_DISABLED": "1",
        "GIT_TERMINAL_PROMPT": "0",
        **({"HTTPS_PROXY": _network.proxy.url, "HTTP_PROXY": _network.proxy.url} if _network.proxy else {}),
        "NO_PROXY": "localhost,127.0.0.1,::1,.local",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }, inst, launch)


# ---------------------------------------------------------------- writing into an instance's state, following no link
# The Kernel prepares an instance's state outside the sandbox, in a directory an earlier round of the instance may have
# written (a resumed session keeps some of it). So every write there goes through _at and _put: directories are opened
# one at a time relative to the one before and never through a link, and a file or link is made under a temporary name
# in its already-open directory and renamed over its name, so whatever an instance left there is replaced, never
# written through.


def _at(dir_fd: int, parts: tuple[str, ...], make: bool = True) -> int:
    """The directory dir_fd/parts..., opened one part at a time without following a link, made when missing (make):
    its descriptor. Raises ValueError when a part is a link or not a directory."""
    fd = os.dup(dir_fd)
    try:
        for part in parts:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                os.mkdir(part, dir_fd=fd)
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as e:
                raise ValueError(f"{'/'.join(parts)}: {part} is a link or not a directory; the Kernel does not write "
                                 "through it") from e
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _put(root: int, rel: str, text: str | None = None, link: Path | None = None, new: bool = False) -> None:
    """Make rel (under the directory root) a file holding text, or a link to `link`, through _at: written under a
    temporary name in its directory and renamed over rel, so a link already at rel is replaced, not followed.
    new: refuse when something is already at rel."""
    *dirs, name = Path(rel).parts
    d = _at(root, tuple(dirs))
    tmp = f".sia-{os.getpid()}-{secrets.token_hex(4)}.tmp"
    try:
        if new:
            try:
                os.stat(name, dir_fd=d, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError(f"a launch only adds files to the fresh home; {rel} is already there")
        if link is not None:
            os.symlink(link, tmp, dir_fd=d)
        else:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=d), "w",
                      encoding="utf-8") as f:
                f.write(text)
        os.rename(tmp, name, src_dir_fd=d, dst_dir_fd=d)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=d)
        except OSError:
            pass
        raise
    finally:
        os.close(d)


def _executable(root: int, rel: str) -> None:
    """Make the regular file rel (under root) executable (0755). Opened through _at, so a link at rel is refused."""
    *dirs, name = Path(rel).parts
    d = _at(root, tuple(dirs))
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=d)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"{rel} is not a regular file; the Kernel does not change its mode")
            os.fchmod(fd, 0o755)
        finally:
            os.close(fd)
    finally:
        os.close(d)


_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _clear_acl(dir_fd: int, name: str, flags: int) -> None:
    """macOS: remove the access control list of dir_fd/name, so the caller can try to remove it once more. macOS gives
    a .Trash folder the ACL "group:everyone deny delete", which makes rmdir fail however empty the folder is; an
    instance whose `rm` moves files there leaves one in its state (#928). Other systems have no such ACL.

    Through a descriptor opened from the directory the walk holds (flags: O_NOFOLLOW, so a link an instance left is
    never opened; O_NONBLOCK, so a pipe does not block): /bin/chmod on a path would follow such a link. A file with
    another name (a hard link) is left alone: the ACL belongs to a file that may have a name outside the state.
    Best effort: what cannot be opened or changed is left as it is, and the caller's own error stands."""
    if SYSTEM != "darwin":
        return
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError:
        return
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode) or st.st_nlink == 1:
            subprocess.run(["/bin/chmod", "-N", f"/dev/fd/{fd}"], pass_fds=(fd,), capture_output=True, timeout=10,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        os.close(fd)


def _rmdir(dir_fd: int, name: str) -> None:
    """rmdir dir_fd/name; when an ACL on the folder is what the system refuses for, remove the ACL and try once more."""
    try:
        os.rmdir(name, dir_fd=dir_fd)
    except PermissionError:
        _clear_acl(dir_fd, name, _DIRECTORY)
        os.rmdir(name, dir_fd=dir_fd)


def _unlink(dir_fd: int, name: str) -> None:
    """unlink dir_fd/name; when an ACL on the file is what the system refuses for, remove the ACL and try once more."""
    try:
        os.unlink(name, dir_fd=dir_fd)
    except PermissionError:
        _clear_acl(dir_fd, name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        os.unlink(name, dir_fd=dir_fd)


def _open_to_empty(name: str, dir_fd: int) -> int:
    """Open the directory dir_fd/name, which is to be removed. One that its owner may not write in lets go of nothing, and a
    program can leave many of them (Go's module cache has no others): its owner may from here on."""
    fd = os.open(name, _DIRECTORY, dir_fd=dir_fd)
    with contextlib.suppress(OSError):
        if os.fstat(fd).st_mode & stat.S_IRWXU != stat.S_IRWXU:
            os.fchmod(fd, stat.S_IRWXU)
    return fd


def _remove_tree(dir_fd: int, name: str) -> None:
    """Remove the directory dir_fd/name and everything under it, following no link: each directory is opened from its
    parent's descriptor with O_NOFOLLOW, and a link is removed as itself. What shutil.rmtree(name, dir_fd=...) does from
    Python 3.11, here for 3.10 too. A name that is a link or not a directory raises OSError and nothing is removed, as
    rmtree does.

    Each directory is listed once (linear in the tree), and at most two descriptors are open whatever the depth: the
    walk holds only the directory it is in, and climbs back through ".." only after checking that it is the directory
    it came down from (device and inode); if the tree was moved meanwhile it stops with OSError. No recursion, so a
    deep tree an instance made exhausts neither the stack nor the descriptors."""
    fd = _open_to_empty(name, dir_fd)
    try:
        # one frame per level from the top: its name in its parent, its identity, its subdirectories still to remove
        stack = [(name, _identity(fd), _files_removed(fd))]
        while stack:
            here, _, pending = stack[-1]
            if pending:
                sub = pending.pop()
                child = _open_to_empty(sub, fd)
                os.close(fd)
                fd = child
                stack.append((sub, _identity(fd), _files_removed(fd)))
                continue
            stack.pop()
            if not stack:
                os.close(fd)
                fd = -1
                _rmdir(dir_fd, here)
                break
            parent = os.open("..", _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = parent
            if _identity(fd) != stack[-1][1]:
                raise OSError(errno.ESTALE, "the tree being removed was moved; stopped")
            _rmdir(fd, here)
    finally:
        if fd >= 0:
            os.close(fd)


def _identity(fd: int) -> tuple[int, int]:
    st = os.fstat(fd)
    return st.st_dev, st.st_ino


def _files_removed(fd: int) -> list[str]:
    """Unlink every entry of the directory fd that is not a directory (a link included); return the directories."""
    with os.scandir(fd) as entries:
        listed = [(e.name, e.is_dir(follow_symlinks=False)) for e in entries]
    for entry, is_dir in listed:
        if not is_dir:
            _unlink(fd, entry)
    return [entry for entry, is_dir in listed if is_dir]


def _clear(d: int, keep: set[tuple[str, ...]], at: tuple[str, ...] = (), stayed: list[str] | None = None) -> None:
    """Remove everything in the directory d except the kept paths (parts under the state directory) and the
    directories on the way to them. A link is removed itself; a directory is entered only through _at.
    stayed: when given, what cannot be removed is added to it, with why, and the rest still goes; else that raises."""
    for name in os.listdir(d):
        here = (*at, name)
        if here in keep:
            continue
        try:
            is_dir = stat.S_ISDIR(os.stat(name, dir_fd=d, follow_symlinks=False).st_mode)
            if is_dir and any(k[:len(here)] == here for k in keep):
                sub = _at(d, (name,), make=False)
                try:
                    _clear(sub, keep, here, stayed)
                finally:
                    os.close(sub)
            elif is_dir:
                _remove_tree(d, name)
            else:
                _unlink(d, name)
        except (OSError, ValueError) as e:
            if stayed is None:
                raise
            stayed.append(f"{'/'.join(here)!r}: {e}")


def prepare_state(inst: Instance, protected: tuple[Path, ...] = (), launch: Launch = PLAIN) -> None:
    """Make the instance's fake home and temp folder. A new start wipes whatever is there, so they are brand new.

    When resuming a session, launch.keep is that session's record (picked per program by the adapter, for example
    .claude/projects/<working folder>/<id>.jsonl and the folder of the same name); only those stay and the rest is
    rebuilt, so settings, memory files, shell and git config and other sessions the instance changed last round never
    reach the next. Then it writes launch.files and links the login files launch needs. Every write goes through _at,
    _put and follows no link (a folder kept from the session may hold links the instance put there).

    The layout is checked before deleting: a wrong state_dir (for example the home folder or a Kernel place) is
    refused before anything is deleted. A leftover the system will not remove even after its ACL is cleared (a locked
    file, a folder whose mode forbids it) raises ConfigError: nothing starts on a state folder that was not wiped."""
    _check_layout(inst, protected, launch)
    login = _login(launch)
    inst.state_dir.parent.mkdir(parents=True, exist_ok=True)
    parent = os.open(inst.state_dir.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        keep = {(inst.home.name, *Path(rel).parts) for rel in launch.keep}
        try:
            if keep:
                state = _at(parent, (inst.state_dir.name,))
                try:
                    _clear(state, keep)
                finally:
                    os.close(state)
            else:
                try:
                    _remove_tree(parent, inst.state_dir.name)
                except FileNotFoundError:
                    pass
        except OSError as e:
            raise ConfigError(f"SIA did not start: it cannot wipe the instance state folder {inst.state_dir} ({e}). "
                              "Nothing starts on a state folder that was not wiped; remove what is left in that folder "
                              "by hand, then start again.") from e
        root = _at(parent, (inst.state_dir.name,))
    finally:
        os.close(parent)
    home = inst.home.name
    try:
        for made in ((inst.tmp.name,), (inst.bin.name,), (home, "Library"), (home, ".claude")):
            os.close(_at(root, made))
        for name in PYTHON_NAMES:
            _put(root, f"{inst.bin.name}/{name}", link=Path(python()))
        # The keychain search path comes from HOME, so the real keychain folder is linked into the fake home (read rule:
        # see the allowlist).
        if inst.keychain:
            _put(root, f"{home}/Library/Keychains", link=HOME / "Library/Keychains")
        _put(root, f"{home}/.claude/settings.json", "{}\n")
        if SYSTEM == "linux" and inst.role in TOOLS_BY_ROLE:  # bwrap_argv mounts both read-only: each must be there
            _put(root, f"{home}/.claude/settings.local.json", "{}\n")
        _put(root, f"{home}/.gitconfig", "" if SYSTEM == "linux" else gitconfig())
        gh = gh_path() if SYSTEM != "linux" else None
        if gh and os.path.dirname(gh) not in BASE_PATH.split(":"):  # gh off the instance's PATH: just that one file
            _put(root, f"{inst.bin.name}/gh", link=Path(gh))
        for rel, text in launch.files:  # beside the Kernel's own files and a kept session's, never over them
            _put(root, f"{home}/{rel}", text, new=True)
        for rel in launch.executable:
            _executable(root, f"{home}/{rel}")
        if login and login.login:  # links to the program's own login: the instance reaches only these files of its login directory
            inst.login_dir.mkdir(parents=True, exist_ok=True)
            for name in (login.login, *login.locks):
                _put(root, f"{home}/{login.at}/{name}", link=inst.login_dir / name)
    finally:
        os.close(root)


def clear_ended(state_dir: Path, keep: Iterable[str]) -> list[str]:
    """Clear the state folder of a call that is over, except `keep`, paths under its home ("." is the whole home).
    Returns what could not be removed, with why."""
    try:
        state = os.open(state_dir, _DIRECTORY)
    except OSError as e:  # the instance may write the folder itself too, and left a link in its place
        return [str(e)]
    stayed: list[str] = []
    try:
        _clear(state, {("home", *Path(x).parts) for x in keep}, stayed=stayed)
    finally:
        os.close(state)
    return stayed


ADOPTED = "adopted"
# A login file is a few KB; anything bigger is not one and is not moved.
LOGIN_MAX_BYTES = 1 << 20


def store_cleaned(login_dir: Path, secret: Secret) -> list[str]:
    """In a program's login directory, remove each of the names an instance may write (the secret's login file and
    its locks) that is not a regular file: a link, a pipe, an empty directory. Only the name goes; nothing it points to
    is touched. Returns the names removed. Left in place, a link there would be followed outside the sandbox (a login
    check, or the person logging in again)."""
    if not secret.login:  # the whole directory is the program's own: nothing is linked, nothing is cleaned
        return []
    removed = []
    for name in (secret.login, *secret.locks):
        p = login_dir / name
        try:
            mode = p.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISREG(mode):
            continue
        try:
            os.rmdir(p) if stat.S_ISDIR(mode) else os.unlink(p)
        except OSError:
            pass
        removed.append(name)
    return removed


def login_stored(login_dir: Path, secret: str) -> bool:
    """The program's own login is in its login directory: the secret's login file is a regular file, after removing
    whatever an instance left in place of one (store_cleaned)."""
    entry = SECRETS[secret]
    store_cleaned(login_dir, entry)
    try:
        return stat.S_ISREG((login_dir / entry.login).lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _open_dirs(anchor: Path, parts: tuple[str, ...]) -> int | None:
    """Open anchor/parts[0]/... one directory at a time, each relative to the one before, following no link
    (O_NOFOLLOW): the descriptor of the last one, None when one of them is not there. Raises OSError when one is a
    link or not a directory."""
    fd = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            try:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                os.close(fd)
                return None
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _read_regular(dir_fd: int, name: str) -> bytes | str | None:
    """The bytes of dir_fd/name when it is a regular file with no other name and at most LOGIN_MAX_BYTES; None when it
    is not there or is a link; else why not (a str). Opened without following a link or waiting on a pipe."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as e:
        return None if e.errno == errno.ELOOP else f"cannot be opened ({e.strerror})"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "is not a regular file"
        if st.st_nlink != 1:
            return "has another name too (a hard link)"
        chunks, size = [], 0
        while size <= LOGIN_MAX_BYTES and (chunk := os.read(fd, LOGIN_MAX_BYTES + 1 - size)):
            chunks.append(chunk)
            size += len(chunk)
        return f"is over {LOGIN_MAX_BYTES} bytes" if size > LOGIN_MAX_BYTES else b"".join(chunks)
    finally:
        os.close(fd)


def adopt_login(inst: Instance, launch: Launch) -> str:
    """After the call: if the program refreshed its login into a new file of its own instead of the link, save it back
    to its login folder (write a temp file, then rename) and point the instance's name back at the link. Returns
    ADOPTED when saved back; "" when there is nothing to save (still a link, or none, or this launch links no login file);
    the reason when it refuses to save back, moving nothing and deleting nothing on the instance's side. The Kernel only
    moves bytes and never reads their content.

    This runs outside the sandbox, on a home the instance wrote, so it follows no link anywhere: from the state
    directory's parent (the Kernel's) down to the login file's directory, each directory is opened relative to the one
    before and refused if it is a link; the file must be a regular file with no other name and at most LOGIN_MAX_BYTES.
    Reading, deleting and linking go through the descriptor of that directory: if a name is swapped afterwards, what is
    touched is still the instance's own directory. A login directory holding anything but regular files under the names
    the instance may write is cleaned first (store_cleaned) and nothing is adopted."""
    _checked(inst, launch)
    login = _login(launch)
    if not login or not login.login:
        return ""
    removed = store_cleaned(inst.login_dir, login)
    if removed:
        return f"{', '.join(removed)} in the login folder is not a regular file; the name was deleted. The login is not saved back this time"
    try:
        home = _open_dirs(inst.state_dir.parent, (inst.home / login.at).relative_to(inst.state_dir.parent).parts)
    except OSError:
        return f"the instance's {login.at} (or a folder above it) is not a folder in its own home; the login is not saved back this time"
    if home is None:
        return ""
    try:
        data = _read_regular(home, login.login)
        if data is None:
            return ""
        if isinstance(data, str):
            return f"the instance's {login.at}/{login.login} {data}; the login is not saved back this time"
        target = inst.login_dir / login.login
        tmp = target.with_name(f"{login.login}.{os.getpid()}.tmp")
        tmp.unlink(missing_ok=True)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
            out.write(data)
        tmp.replace(target)
        try:
            os.unlink(login.login, dir_fd=home)
            os.symlink(target, login.login, dir_fd=home)
        except OSError:
            pass  # the name changed under us; the home is rebuilt before the next start anyway
        return ADOPTED
    finally:
        os.close(home)


def reads_keychain(kernel_dir: Path) -> bool:
    """Whether instances read the keychain (#22): on macOS, unless the Kernel holds Claude Code's own long-lived login
    (kernel/claude_login.py), which a launch naming the claude-token secret gets in a pipe instead. Linux has none."""
    return SYSTEM != "linux" and not claude_login.has_token(kernel_dir)


# What a person does so instances stop reading the keychain (reads_keychain), in the words the Kernel says it.
KEYCHAIN_OFF = "store a login of SIA's own for Claude Code (#22)"


def handed_over(inst: Instance, launch: Launch, kernel_dir: Path) -> tuple[dict[str, str], tuple[int, ...]]:
    """The token the Kernel holds for this launch, written into a pipe: (the variable naming the read end, the fds to
    pass). Only when the instance does not read the keychain and the Kernel has the token (#22); else nothing."""
    _checked(inst, launch)
    secret = SECRETS.get(launch.secret)
    if not secret or not secret.pipe or inst.keychain or not claude_login.has_token(kernel_dir):
        return {}, ()
    r, w = os.pipe()
    try:
        os.write(w, claude_login.read_token(kernel_dir))
    finally:
        os.close(w)
    return {secret.pipe: str(r)}, (r,)


# ---------------------------------------------------------------- the way out of the Linux sandbox (ADR-0039, ADR-0047)
# Inside the sandbox a launch with a way out (Launch.egress, Launch.packages) runs behind agents.EGRESS_BOOT, which listens
# on EGRESS_PORT there and joins each connection to EGRESS_SOCKET in the instance's state folder. serving_egress serves
# that socket from outside for the length of the start (kernel/egress.py): CONNECT to the launch's hosts on 443 only.
EGRESS_SOCKET = "egress.sock"
EGRESS_PORT = 8766


@contextlib.contextmanager
def serving_egress(inst: Instance, launch: Launch):
    """The egress relay of one start, for a launch with a way out (and nothing for any other): the hosts of the
    instance's program family (supply.Program.egress) for Launch.egress, and the hosts in Launch.packages, through the proxy
    the Kernel config names (or directly without one). Yields the relay (None without one); it is stopped, and its socket
    removed, when the start ends."""
    if not (launch.egress or launch.packages):
        yield None
        return
    _checked(inst, launch)
    proxy = _network.proxy
    own = supply.program(inst.program).egress if launch.egress else ()
    relay = egress.Relay((*own, *launch.packages), (proxy.host, proxy.port) if proxy else None)
    try:
        relay.start(str(inst.state_dir / EGRESS_SOCKET))
    except OSError as e:
        raise ConfigError(f"SIA did not start the call: its way out of the sandbox did not open ({e}). Put the SIA "
                          "home in a shorter path if it says the path is too long.") from None
    try:
        yield relay
    finally:
        relay.stop()


def sandbox_problem(shown: Iterable[Path] = (), command: Iterable[str] = ("true",)) -> str:
    """Why instances cannot be sandboxed on this machine, for `sia doctor` and, on Linux, before every Run
    (require_sandbox): "" when a program that does nothing runs in the sandbox program (sandbox-exec on macOS; on
    Linux bwrap, with the same namespaces and flags an instance gets). shown, command: on Linux another program to run there, and
    the folders that it needs (python_problem). Of this process's environment it gets as little as an instance does."""
    tmp = None
    try:
        require_supported_system()
        if SYSTEM == "linux":
            if not os.access(BWRAP, os.X_OK):
                return f"there is no sandbox program at {BWRAP} (bubblewrap)"
            tmp = Path(tempfile.mkdtemp(prefix="sia-probe-"))
            binds = [x for p in shown for x in ("--ro-bind", str(p), str(p))]
            argv = [BWRAP, *bwrap_base(tmp), *binds, "--", *command]  # true: on the Kernel's PATH, inside the system folders
        else:
            argv = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"]
        p = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, env={"PATH": BASE_PATH})
    except ConfigError as e:
        return str(e)
    except subprocess.TimeoutExpired as e:
        return f"the sandbox program gave no answer in {e.timeout:.0f} seconds"
    except OSError as e:
        return f"the sandbox program does not run ({type(e).__name__}: {e})"
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
    return "" if p.returncode == 0 else f"the sandbox program failed: {' '.join(p.stderr.split())[-200:]}"


# Ubuntu 24.04 lets no unprivileged program make a user namespace unless an AppArmor profile allows it; bubblewrap
# then fails ("setting up uid map: Permission denied"). The fix allows it for /usr/bin/bwrap alone, which is narrower
# than turning the rule off for every program (sysctl). SIA prints it and never runs it: it is a system setting.
APPARMOR_RULE = "/proc/sys/kernel/apparmor_restrict_unprivileged_userns"
APPARMOR_FIX = (
    "Ubuntu's AppArmor rule on user namespaces stops bubblewrap here. Let /usr/bin/bwrap alone make them, once, as "
    "an administrator (SIA does not do this for you):\n"
    "sudo sh -c 'printf \"%s\\n\" \"abi <abi/4.0>,\" \"include <tunables/global>\" "
    "\"profile bwrap /usr/bin/bwrap flags=(unconfined) {\" \"  userns,\" \"  include if exists <local/bwrap>\" \"}\" "
    "> /etc/apparmor.d/bwrap && systemctl reload apparmor'")


def sandbox_fix() -> str:
    """How to make the sandbox program start on this machine, in plain words: for `sia doctor` and the refusal
    before a Run."""
    if SYSTEM != "linux":
        return "On macOS /usr/bin/sandbox-exec ships with the system."
    if not os.access(BWRAP, os.X_OK):
        return "Install bubblewrap (Debian and Ubuntu: sudo apt-get install bubblewrap). SIA runs AI only inside it."
    try:
        restricted = Path(APPARMOR_RULE).read_text().strip() == "1"
    except OSError:
        restricted = False
    if restricted:
        return APPARMOR_FIX
    return ("bubblewrap needs unprivileged user namespaces. Inside a container (Docker, Podman, most CI) it cannot "
            "make them and SIA runs no AI outside it: run SIA on the machine itself or in a virtual machine. "
            "Elsewhere, check that user namespaces are on (sysctl user.max_user_namespaces is above 0).")


_sandbox_started: set[str] = set()


def require_sandbox() -> None:
    """Linux, before a Run: refuse, with the fix, when bwrap cannot start a sandbox here (not installed, or stopped by
    the system: Ubuntu's AppArmor rule, a container), or the Kernel's own Python does not start in one. Once both have started,
    this process does not ask again."""
    if BWRAP in _sandbox_started:
        return
    if why := sandbox_problem():
        raise NoRunMayStart(f"SIA did not start: it runs AI only in the sandbox, and {why}.\n{sandbox_fix()}")
    if why := python_problem():
        raise NoRunMayStart(f"SIA did not start: its own part runs on {sys.executable}, and {why}.\n"
                            f"Run SIA with the Python of your package manager, by its full path: {SYSTEM_PYTHON}")
    _sandbox_started.add(BWRAP)


def python_problem() -> str:
    """Why the Python running the Kernel cannot run inside the sandbox (orchestration, checks and SIA's own commands
    run on it there): "" when it can. On macOS its folders must not be ones the sandbox hides (a home folder's
    pyenv, uv or conda). On Linux it is started there: one that needs more than its own folder and the system's, such as
    that of Nix or Homebrew, looks right from outside."""
    if SYSTEM == "linux":
        try:
            roots = python_roots()
        except ConfigError:
            return "its folder holds your home folder or SIA's own code, which the sandbox never shows"
        why = "" if sandbox_problem() else sandbox_problem(roots, no_core(["true"]))  # with no sandbox at all, that is what is wrong
        return f"it does not start in the sandbox ({why})" if why else ""
    inside = [p for p in {os.path.realpath(x) for x in (sys.prefix, sys.base_prefix, sys.executable)} if hidden(p)]
    return f"it is installed in {sorted(inside)[0]}, which the sandbox cannot read" if inside else ""


def require_supported_system() -> None:
    if SYSTEM not in ("darwin", "linux"):
        raise ConfigError(f"SIA cannot run on this system yet ({SYSTEM})")


def crash_in_silence() -> None:
    """macOS. A program that crashes gets a window on the person's screen, "Google Chrome quit unexpectedly.", and a report in
    their Library. What crashes in the sandbox is the business of its Run, which reads how it ended, and a browser cannot even
    start there. The system hears of a crash through a port that a process has from the one that started it, so this process
    gives its own up before it starts one. From then on nothing is heard of its own crash or of anything else it starts."""
    if sys.platform != "darwin":  # some tests on Linux only build the command
        return
    import ctypes
    lib = ctypes.CDLL(None)
    corpse_notify = 1 << 13  # EXC_MASK_CORPSE_NOTIFY in mach/exception_types.h
    lib.task_set_exception_ports(ctypes.c_uint.in_dll(lib, "mach_task_self_"), corpse_notify, 0, 1, 0)


def sandboxed_argv(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (),
                   cwd: Path | None = None, launch: Launch = PLAIN) -> list[str]:
    """cwd: the current folder in the sandbox, used only on Linux (on macOS the cwd of the started process sets it);
    unset, it is the write area."""
    require_supported_system()
    if SYSTEM == "linux":
        return bwrap_argv(inst, argv, protected, cwd, launch)
    crash_in_silence()
    return ["/usr/bin/sandbox-exec", "-p", build_profile(inst, protected, launch), *argv]


def run_sandboxed(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (),
                  cwd: Path | None = None, timeout: float = 60, launch: Launch = PLAIN) -> subprocess.CompletedProcess:
    """Run any command in the instance's sandbox and environment (used directly by the tampering tests); launch is one
    launch of the kind of program whose grants apply.
    Its stdin, if it has one, goes to the command; a launch with a way out has its egress relay served meanwhile."""
    if not inst.home.exists():
        prepare_state(inst, protected, launch)
    given = {"stdin": subprocess.DEVNULL} if launch.stdin is None else {"input": launch.stdin}
    with serving_egress(inst, launch):
        return subprocess.run(
            sandboxed_argv(inst, argv, protected, cwd, launch), env=build_env(inst, launch),
            cwd=str(cwd or inst.write_zone), capture_output=True, text=True, timeout=timeout, **given,
        )


# Run in the sandbox on one file: read its first byte, after resolving its path (every folder above it is looked up)
# when a second argument says so. Exit 0, or why not on standard error.
READ_CHECK = ("import os, sys\n"
              "try:\n"
              "    if sys.argv[2:]:\n"
              "        os.path.realpath(sys.argv[1], strict=True)\n"
              "    open(sys.argv[1], 'rb').read(1)\n"
              "except OSError as e:\n"
              "    sys.exit(f'{e.strerror}: {e.filename}')\n")
READ_CHECK_SECONDS = 10


def unreadable(inst: Instance, launch: Launch, file: Path, protected: tuple[Path, ...], program: str) -> str:
    """Why the program of this launch cannot read file in its sandbox, or "" when it can: one short command under the
    same rules (about 30 ms) opens the file, and resolves its path first unless the program is known to open paths as
    they are (supply.Program.opens_paths). It cannot tell what limits the program sets on itself."""
    first = () if supply.program(program).opens_paths else ("resolve",)
    try:
        p = run_sandboxed(inst, [python(), "-I", "-S", "-c", READ_CHECK, str(file), *first], protected,
                          timeout=READ_CHECK_SECONDS, launch=replace(launch, stdin=None, egress=False, packages=()))
    except (OSError, subprocess.SubprocessError) as e:
        return f"the check did not run ({type(e).__name__})"
    return "" if p.returncode == 0 else (p.stderr.strip().splitlines() or [f"exit code {p.returncode}"])[-1][:300]


# ---------------------------------------------------------------- the one call out for remote checks (ADR-0030 section 5)

SSH = "/usr/bin/ssh"


def ssh_argv(host: str, command: str) -> list[str]:
    """host can only be an alias in ~/.ssh/config (candidate_checks.remote_checks checked it). No password prompt, the host
    key must be known, nothing is forwarded."""
    options = ("BatchMode=yes", "StrictHostKeyChecking=yes", "ConnectTimeout=15", "ServerAliveInterval=15",
               "ServerAliveCountMax=4", "ForwardAgent=no", "ForwardX11=no", "ClearAllForwardings=yes",
               "PermitLocalCommand=no", "ControlMaster=no", "ControlPath=none")
    return [SSH, "-T", *(x for o in options for x in ("-o", o)), "--", host, command]


def start_ssh(host: str, command: str) -> subprocess.Popen:
    """Start ssh outside the sandbox: it uses the user's login, so only commands the Kernel itself fixed get here. The
    environment is written from nothing."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(HOME), "LANG": "C.UTF-8"}
    if os.environ.get("SSH_AUTH_SOCK"):
        env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    return subprocess.Popen(ssh_argv(host, command), env=env, cwd="/", bufsize=0, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def usd_arg(amount) -> str:
    """An amount on the command line: written as is, not rounded (rounding could come out a little above the plan usage left)."""
    return format(Decimal(str(amount)), "f")


SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|ses_[0-9A-Za-z]{8,64}"
                         r"|mvs_[0-9a-f]{32}")


def checked_session_id(s: str) -> str:
    """A session id must be a UUID, OpenCode's ses_... or MiniMax Code's mvs_... (it goes into command lines and file
    names); anything else is refused."""
    if not SESSION_ID.fullmatch(s):
        raise ValueError(f"The session id has the wrong form: {s!r}")
    return s
