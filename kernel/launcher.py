"""内核侧启动器：用 macOS sandbox-exec（Linux 上 bwrap）以写死的规则启动一个实例。

本文件属于受保护的内核（ADR-0006、ADR-0007）。读写放行清单只在这里定义；SIA 可改部分和智能体实例都改不到它
（由下面的沙箱规则落实）。智能体程序的一次启动是数据（Launch）：命令行和模型由 kernel/agents.py 的适配给出，
它另要的放行和凭据只能从这里的 GRANTS、SECRETS 里按名字挑，规则由这里写（ADR-0017 2026-12-13 的补记）。

一个实例能碰到的位置：
- 本次尝试目录（attempt_dir）：可读。其中 impl/ 是实现区，review/ 是把关区；
  动手方只能写 impl/，把关方只能写 review/。
- 实例状态目录（state_dir）：由内核新建，放实例的假主目录（其中 .claude 就是这个实例独立的
  Claude 配置目录）和临时目录，可读写。新启动时整个清掉重建；恢复会话时只保留
  这次启动说要留的会话记录（Launch.keep），其余照样清掉重建。
- 放行清单 READ_ALLOWLIST 里的路径：只读。
主目录、其他用户目录、外接卷、系统临时目录一律不可读；以上之外的位置一律不可写。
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
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from kernel import claude_login, egress, supply
from kernel.limits import ConfigError

SYSTEM = sys.platform
HOME = Path(os.path.realpath(Path.home()))
KERNEL_CODE_DIR = Path(os.path.realpath(Path(__file__).parent))

# ---------------------------------------------------------------- 启动参数（写死）

ROLES = ("implementer", "reviewer")

# 编排方案（SIA 可改部分）也作为一个沙箱进程运行：它只决定"下一步让谁做什么"，
# 能读本次尝试目录，只能写自己的状态目录，碰不到内核存储（任务单 #12）。
ORCHESTRATOR = "orchestrator"

# 分诊 Agent（ADR-0022）：替决定方给出决定的智能体实例。和这次 Run 的动手方、把关方不同席：独立会话，
# 尝试目录是内核另建的一个只放材料的目录（不是实现区，也不是审查副本），只能写其中的 review/。
TRIAGE = "triage"

# 看护 Agent（ADR-0026）：内核定时叫起来替决定方做例行事的实例。不属于任何一次 Run：尝试目录是内核另建的、
# 只放材料的目录（materials/ 只读），只能写其中的 review/。它只提议，动作由内核核对后执行（kernel/keeper.py）。
KEEPER = "keeper"

# 实例只能用这些内置工具；不加载任何 MCP 服务器；只读"user"层设置（即每次新建的
# 假主目录里的设置，内容由内核写），忽略工作目录里的 project/local 设置，
# 所以实例在自己的区域里放设置文件改不了下次启动的参数。
# Skill 与 Agent 供 mattpocock-skills 的工作流使用（技能本身、以及 code-review 等技能派出的
# 子智能体）；子智能体与主实例在同一进程里，受同一个沙箱约束。
ALLOWED_TOOLS = "Bash Read Edit Write Glob Grep Skill Agent"
# 看护 Agent（ADR-0026）只读材料、写一个 JSON：不给 Bash（跑不了命令，也就用不了 gh、curl）、不给子智能体和技能。
# 这是 Claude Code 自己按工具名单拦的，不是沙箱规则：沙箱那一层（能连出去的地址、读得到的文件）和别的实例一样。
# The triage Agent and the core reviewer (which runs as TRIAGE) only read the material they are handed and write an
# answer: no Bash, no sub-agents, no skills (a skill can grant tools), so neither can run the material's code. In the
# live home's 81 triage calls before this, Bash only ever printed the four material files (Read does that).
TOOLS_BY_ROLE = {KEEPER: "Read Write Glob Grep", TRIAGE: "Read Write Edit Glob Grep"}
# Claude Code also reads the user settings in the instance's home, and a settings file can allow a tool or add a hook
# that runs a command. So for these roles the sandbox keeps them as the Kernel wrote them: the files, and the folders
# they sit in, cannot be written, moved or replaced (fixed_settings). No live instance ever wrote one (8,248 homes).
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")

# 实例加载的插件（用户本人要求两个实例都装 mattpocock-skills）。内核自己持有一份固定版本的副本
# （kernel/vendor/mattpocock-skills，取自插件 1.3.2 的 .claude-plugin/、skills/ 与 MIT 许可证
# LICENSE；node_modules 等只供插件作者开发用的文件不在内），以 --plugin-dir 按会话加载。
# 用户升级或改动自己装的插件，不影响 SIA；副本只能经内核变更改动（实例写不了内核代码）。
# 每次启动 Claude Code 前，内核按 PLUGINS 里登记的 sha256 校验每一份副本，有任何改动（改、增、删文件，
# 出现符号链接）就拒绝启动。换版本时：替换副本，用 plugin_digest() 算出新值写进 PLUGINS，同步 ADR-0006。

# 副本里出现也不算改动的文件：访达打开目录时会自动生成 .DS_Store，它不是技能内容，Claude Code 也不读。
PLUGIN_COPY_IGNORED = (".DS_Store",)


class PluginCopyChanged(ConfigError):
    """内核持有的插件副本与登记的校验值不一致；str() 是给人看的大白话说明。"""


def plugin_digest(root: Path) -> str:
    """插件副本的内容指纹：按相对路径排序，对每个文件的路径和内容做 sha256。

    副本里只应有普通文件和目录；遇到符号链接（可能指向副本之外）或其他特殊文件直接报错。
    PLUGIN_COPY_IGNORED 里的文件不计入。"""
    if root.is_symlink():
        raise PluginCopyChanged(f"插件副本目录本身是符号链接：{root}")
    h = hashlib.sha256()
    for p in sorted(root.rglob("*"), key=lambda q: q.relative_to(root).as_posix()):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            raise PluginCopyChanged(f"插件副本里出现了符号链接：{rel}")
        if p.is_dir():
            h.update(rel.encode() + b"/\0")  # 目录也计入，新增空目录同样算改动
            continue
        if p.name in PLUGIN_COPY_IGNORED and p.is_file():
            continue
        if not p.is_file():
            raise PluginCopyChanged(f"插件副本里出现了非普通文件：{rel}")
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
        held = f"内核持有的技能副本（{self.name} {self.version}，在 {self.copy}）"
        if not (self.copy / ".claude-plugin/plugin.json").is_file():
            raise PluginCopyChanged(f"SIA 没有启动 Claude Code：找不到{held}。")
        try:
            actual = plugin_digest(self.copy)
        except PluginCopyChanged as e:
            raise PluginCopyChanged(f"SIA 没有启动 Claude Code：{held}被改动过（{e}）。") from None
        if actual != self.sha256:
            raise PluginCopyChanged(
                f"SIA 没有启动 Claude Code：{held}被改动过，和登记的不一样"
                f"（登记 {self.sha256[:12]}…，实际 {actual[:12]}…）。"
                f"如果是有意换技能版本，须经内核变更：替换副本并更新 kernel/launcher.py 的 PLUGINS 里 {self.name} 的 sha256；"
                "否则请把副本恢复原样（例如用 git 检出这个目录）。")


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

# GitHub 命令行工具 gh 的登录配置目录（ADR-0010：第一版实例直接用本机已登录的 gh 和 git）。
# 实例的 HOME 是假主目录，所以经环境变量 GH_CONFIG_DIR 指向真实位置，只读放行其中两个文件。
GH_CONFIG_DIR = HOME / ".config/gh"

# 进程环境从零构造，不继承调用方的环境变量（调用方环境里可能有桌面应用的通信
# 套接字和令牌等）。
# Homebrew 排在系统目录前面：沙箱里 /usr/bin 下的 git 是经 xcrun 转发的，xcrun 写不了系统临时目录
# 里的缓存，每次多花约 1.2 秒（实测）。
BASE_PATH = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# 实例敲 python3 / python 得到的就是内核自己的解释器（内核跑检查也用它）：内核每次在实例的状态目录
# 里放一个只含这两个链接的目录，排在 PATH 最前面。/usr/bin/python3 是 Xcode 的转发程序，在沙箱里
# 直接失败；Homebrew 的 python3 能跑，但不一定和内核是同一个版本。
PYTHON = sys.executable
PYTHON_NAMES = ("python3", "python")

# ---------------------------------------------------------------- Linux（ADR-0030）

# 沙箱程序写死这一个位置，不从配置、环境里来：找不到就不开工，没有不隔离的退路。
BWRAP = "/usr/bin/bwrap"
LINUX_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Linux 的沙箱和 macOS 相反：默认什么都看不见，只挂进下面这些（只读），加上这次的现场和实例自己的目录。
# 不挂的就是没有：主目录、别的现场、/run、/var（docker 的套接字在那里）。
LINUX_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
LINUX_ETC = ("ssl", "ca-certificates", "passwd", "group", "alternatives", "ld.so.cache", "localtime")
# 配置 sandbox_read 里不许写的：系统的运行时目录，和用户放登录的地方。主目录、SIA 主目录和它们的上级另外查。
NEVER_READ = ("/run", "/var/run", "/proc", "/sys", "/dev", "/etc", "/root",
              *(str(HOME / n) for n in (".ssh", ".config", ".claude", ".codex", ".gnupg", ".docker", ".aws", ".sia")))

# ---------------------------------------------------------------- where the programs the Kernel runs are
# One place finds each program the Kernel runs, every time it runs one (find), so an update by the program's own
# installer counts from the next launch: the path the Kernel config's "tools" names ({"claude-code": "/abs/path",
# "codex": ..., "gh": ...}; there and nowhere else), else the places its installer puts it
# (supply.Program.known; gh: BASE_PATH's directories, then /usr/local/bin), else the Kernel's own PATH. git is not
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
        known = tuple(f"{d}/{name}" for d in (*BASE_PATH.split(":"), "/usr/local/bin")) if name == "gh" else ()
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
    """实例的 git 配置（内核每次写进假主目录）：访问 github.com 时只用 gh 的登录取凭据。
    先用空值清掉系统配置里的 osxkeychain 助手：实测 /usr/bin/git 自带的那个助手不在钥匙串条目的
    信任列表里，无人值守时取不到密码（fatal: failed to get: 100001）。改用 gh 后 git 与 gh 共用
    同一份登录，不需要再放行别的位置。没有 gh 时实例里的 git 也就取不到 GitHub 凭据。"""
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

# ---------------------------------------------------------------- 放行清单

# 读：被整体拒绝的根。主目录之外，还拒绝其他用户目录、外接卷和系统临时目录，
# 因为那里也可能有用户的私人数据（例如其他会话的临时文件）。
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

# 读：在上面被拒绝的根里额外放行的路径。每一条都写明为什么必须放、有什么风险，
# 增删必须同步更新 ADR-0006。（本次尝试目录与实例状态目录按次放行，不在此列。）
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
        "why": f"实例都要用 {plugin.name} 插件，技能文件在内核持有的副本里；不能读就加载不了技能。",
        "risk": "只读，只放这一个目录（内核代码的其余部分仍读不到）。内容是公开发布的插件（技能说明、"
                "MIT 许可证），不含用户数据；实例改不了它，内核每次启动前校验它没被改动。",
    } for plugin in PLUGINS.values()),
    {
        "path": str(GH_CONFIG_DIR),
        "kind": "literal",
        "keychain": True,
        "why": "gh 要能看到自己的配置目录（ADR-0010：实例直接用本机已登录的 gh）。",
        "risk": "只放目录本身（能列出里面的文件名），不含其中其他文件的内容。",
    },
    *({
        "path": str(GH_CONFIG_DIR / name),
        "kind": "literal",
        "keychain": True,
        "why": why,
        "risk": "只读。实测本机这个文件里没有令牌（gh 的令牌在钥匙串里，钥匙串另有放行），"
                "但内容是用户的 GitHub 账户设置；配合钥匙串放行，实例持有用户完整的 GitHub 登录，"
                "能操作用户账号下所有仓库，不只是 sia（ADR-0010 已接受）。",
    } for name, why in (
        ("hosts.yml", "gh 从这里得知登录的是哪个 GitHub 账号，再去钥匙串取对应的令牌；读不到就报未登录。"),
        ("config.yml", "gh 的一般设置（协议、编辑器、别名等）；读不到时 gh 报错退出。"),
    )),
    {
        "path": str(HOME / "Library/Keychains"),
        "kind": "subpath",
        "keychain": True,
        "why": "Claude Code 的登录凭据存在用户的登录钥匙串里，钥匙串文件在这个目录；"
               "不放行就无法登录认证。",
        "risk": "实例可以用 security 命令读出 Claude Code 自己的登录凭据，以及其他"
                "允许 security 命令免确认读取的钥匙串条目；还能列出所有条目的名称"
                "（服务名、账户名），这属于工作目录外的私人信息。只读，不能改写。"
                "gh（以及经 gh 取凭据的 git）的 GitHub 令牌也在钥匙串里，靠这一条才能用；"
                "所以实例持有用户完整的 GitHub 登录（ADR-0010 已接受）。去掉这一条要同时换掉"
                "两种登录：Claude Code 改用 CLAUDE_CODE_OAUTH_TOKEN（用户本人运行一次 claude "
                "setup-token，#22），GitHub 改走内核窄通道（#19）。",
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
_PROXY = re.compile(r"http://(?P<host>[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?):(?P<port>[0-9]{1,5})/?")
NETWORK_HINT = ('"network": {"proxy": "http://127.0.0.1:7890"} when this machine reaches the internet through an HTTP '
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
        return f"SIA did not start: {', '.join(never)} does not run on Linux yet."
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
    IPv6 closed. Per-family forms only (see above)."""
    ports = (*proxy_ports(), *program_ports(program))
    return [
        "(deny network-outbound (remote unix-socket))",
        # 唯一放行的 unix 套接字：系统域名解析服务。不放行就解析不了域名、上不了网；
        # 它只回答域名查询，不能替调用方运行命令或读文件。
        '(allow network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))',
        '(deny network-outbound (remote ip4 "localhost:*"))',
        '(deny network-outbound (remote ip6 "*:*"))',
        *(f'(allow network-outbound (remote ip4 {q(port)}))' for port in ports),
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

# 内核配置 program_env：按智能体程序另给的代理变量（checked_program_env 核对，use_program_env 记下）。
# 只许写代理变量，值只许指向本机的端口；写了的端口对这个程序的实例放行。实例自己改不到。
PROXY_NAMES = ("https_proxy", "http_proxy", "all_proxy", "no_proxy", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY")
_LOCAL_PROXY = re.compile(r"(?:http|socks5h?)://(?:127\.0\.0\.1|localhost):(\d{2,5})")
_NO_PROXY = re.compile(r"[A-Za-z0-9.:,*_-]{1,200}")
_program_env: dict = {}


def checked_program_env(value) -> dict:
    """内核配置 program_env：{"codex": {"all_proxy": "socks5://127.0.0.1:7891", ...}}。写得不对抛 ConfigError。"""
    if value is None:
        return {}
    hint = "要写成 {\"codex\": {\"https_proxy\": \"http://127.0.0.1:端口\", \"all_proxy\": \"socks5://127.0.0.1:端口\"}}"
    if not isinstance(value, dict) or not all(isinstance(v, dict) for v in value.values()):
        raise ConfigError(f"SIA 没有启动：内核配置里的 program_env {hint}。")
    for program, env in value.items():
        if program not in ("claude-code", "codex"):
            raise ConfigError(f"SIA 没有启动：内核配置 program_env 里不认识程序 {program!r}，只认 claude-code 和 codex。")
        for name, text in env.items():
            if name not in PROXY_NAMES:
                raise ConfigError(f"SIA 没有启动：内核配置 program_env 只许写代理变量 {list(PROXY_NAMES[:4])}（大小写都行），"
                                  f"写的是 {name!r}。")
            pattern = _NO_PROXY if name.lower() == "no_proxy" else _LOCAL_PROXY
            if not isinstance(text, str) or not pattern.fullmatch(text):
                raise ConfigError(f"SIA 没有启动：内核配置 program_env 里 {program} 的 {name} 写的是 {text!r}，{hint}。")
    return {program: dict(env) for program, env in value.items()}


def use_program_env(checked: dict) -> None:
    _program_env.clear()
    _program_env.update(checked)


def program_env(program: str) -> dict:
    return dict(_program_env.get(program, {}))


def program_ports(program: str) -> tuple[str, ...]:
    """这个程序的代理变量指向的本机端口（写成 sandbox 规则里的 localhost:端口）。"""
    found = (_LOCAL_PROXY.fullmatch(v) for k, v in _program_env.get(program, {}).items() if k.lower() != "no_proxy")
    return tuple(sorted({f"localhost:{m.group(1)}" for m in found if m}))

# 系统服务（mach / XPC）：默认一律拒绝，只放行下面这些（任务单 #24）。系统服务在沙箱外运行，
# 能替调用方读写它管的数据（通讯录、日历、照片、定位、剪贴板、偏好设置），或启动别的应用；
# 默认允许时实例可以借道。清单是实测得出的最小集合：从全部拒绝出发，跑 Claude Code 登录与小任务、
# gh、git（经 gh 取凭据）、python3、zsh 常用命令，哪项坏了才逐项放回对应的服务（ADR-0006，#24）。
# 增删必须同步更新 ADR-0006 并重跑 tests/test_isolation.py。
MACH_SERVICES_ALLOWLIST = (
    {
        "name": "com.apple.SecurityServer",
        "keychain": True,
        "why": "钥匙串服务。Claude Code 从钥匙串取登录凭据，gh（以及经 gh 取凭据的 git）从钥匙串取 "
               "GitHub 令牌；拒绝后 Claude Code 报未登录、gh 报 HTTP 401。",
        "risk": "与钥匙串目录的读放行是同一件事（ADR-0010 已接受）：实例能读出允许免确认读取的条目、"
                "列出条目名称，也可能经这个服务增删改条目（未实测，测试不碰真实钥匙串）。",
    },
    {
        "name": "com.apple.trustd.agent",
        "why": "证书校验服务。gh 用它校验 HTTPS 证书；拒绝后 gh 报 "
               "x509: OSStatus -26276，访问不了 GitHub。",
        "risk": "只做证书信任判断，不管用户数据。",
    },
)

# ---------------------------------------------------------------- 一次启动（Launch）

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
    keep: tuple[str, ...] = ()               # a resumed session's files under the home, kept when it is cleared
    agent: bool = False                      # an agent call (calls.call sets it): its environment carries AGENT_MARK
    # Linux: the program reaches the hosts of its supply.Program.egress through the Kernel's egress relay (ADR-0039):
    # its argv starts with the boot that joins EGRESS_PORT in the sandbox to EGRESS_SOCKET (agents.EGRESS_BOOT)
    egress: bool = False
    stdin: str | None = None                 # written to the program's standard input (a prompt too long for argv)

    def __post_init__(self) -> None:
        unknown = [g for g in self.grants if g not in GRANTS] + [s for s in (self.secret,) if s and s not in SECRETS]
        if unknown:
            raise ValueError(f"not in launcher.GRANTS or launcher.SECRETS: {unknown}")
        for rel in (*(rel for rel, _ in self.files), *self.keep):  # "" and "." have no parts: the whole home
            if not Path(rel).parts or Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError(f"files and kept files are paths under the instance's home: {rel!r}")


PLAIN = Launch(())


def _login(launch: Launch) -> Secret | None:
    """The secret of this launch when it links login files from the instance's login directory."""
    secret = SECRETS.get(launch.secret)
    return secret if secret and secret.login else None


# The variables a launch may add to the base environment, by program family: exactly these names, nothing else.
LAUNCH_ENV = {"codex": ("CODEX_HOME",)}  # Codex's home is the .codex of its fake home
# In the environment of every agent call (Launch.agent), never of a check the Kernel runs itself: bin/test reads it to
# refuse a whole-suite run, which outlasts one call. It saves a call's time; it is no safety limit.
AGENT_MARK = "SIA_AGENT"


def _checked(inst: Instance, launch: Launch) -> None:
    """A launch against the program family it starts (Instance.program): the variables it adds are in LAUNCH_ENV for
    that family, compared exactly; its secret belongs to that family (Secret.family); a way out only on Linux, for a
    family with hosts to reach (supply.Program.egress)."""
    extra = [name for name, _ in launch.env if name not in LAUNCH_ENV.get(inst.program, ())]
    if extra:
        raise ValueError(f"a launch of {inst.program} may not add {extra} to the environment (launcher.LAUNCH_ENV)")
    if launch.secret and SECRETS[launch.secret].family != inst.program:
        raise ValueError(f"{launch.secret} is {SECRETS[launch.secret].family}'s secret, not {inst.program}'s")
    if launch.egress and (SYSTEM != "linux" or not supply.program(inst.program).egress):
        raise ValueError(f"a launch of {inst.program} has no way out of the sandbox here (supply.Program.egress, Linux)")


def ancestors(p: Path) -> list[str]:
    out = []
    for a in [p, *p.parents]:
        out.append(str(a))
    return out


# ---------------------------------------------------------------- 沙箱规则


@dataclass(frozen=True)
class Instance:
    role: str
    attempt_dir: Path  # 含 impl/ 与 review/
    state_dir: Path    # 实例的假主目录与临时目录放在这里，内核每次新建
    # The supplier family whose program runs here (supply.program(name).family). Only a key into the Kernel's own
    # per-program tables (program_env, plan readings): what the program needs comes in its Launch.
    program: str = "claude-code"
    login_dir: Path | None = None    # the program's own login directory, when its Launch links login files from it
    # 读不读钥匙串（#22）。内核存着 Claude Code 的专用长期登录时为 False：钥匙串目录、钥匙串服务、
    # gh 的登录配置一概不放行（标着 "keychain" 的放行项都去掉），实例里也就没有 GitHub 登录。
    keychain: bool = True
    # Linux：内核配置 sandbox_read 里列的只读目录（编译工具、Node）。macOS 上不看它。
    read: tuple[Path, ...] = ()
    # 这次调用在 Line 的哪一站（没有站就空着）：只用来按内核配置 models.stations 挑模型。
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
    return json.dumps(s)  # SBPL 字符串字面量与 JSON 字符串兼容（转义引号与反斜杠）


def claude_binary() -> Path:
    return program_file("claude-code")


def _check_layout(inst: Instance, protected: tuple[Path, ...], launch: Launch = PLAIN) -> None:
    if inst.role not in (*ROLES, ORCHESTRATOR, TRIAGE, KEEPER):
        raise ValueError(f"未知角色：{inst.role}")
    _checked(inst, launch)
    for p in (inst.attempt_dir, inst.state_dir):
        if not p.is_absolute() or p != Path(os.path.realpath(p)):
            raise ValueError(f"路径必须是解析后的绝对路径：{p}")
    login = _login(launch)
    if login:
        if inst.login_dir is None or not inst.login_dir.is_absolute() \
                or inst.login_dir != Path(os.path.realpath(inst.login_dir)):
            raise ValueError(f"链接登录文件的实例要有解析后的绝对路径的登录目录：{inst.login_dir}")
    for allowed in (inst.attempt_dir, inst.state_dir, *((inst.login_dir,) if login else ())):
        for prot in (KERNEL_CODE_DIR, *protected):
            if allowed == prot or prot in allowed.parents or allowed in prot.parents:
                raise ValueError(f"放行路径 {allowed} 与内核位置 {prot} 重叠")


def build_profile(inst: Instance, protected: tuple[Path, ...] = (), launch: Launch = PLAIN) -> str:
    """生成该实例的 SBPL 沙箱规则。protected：调用方声明的内核存储位置，只用于重叠检查。
    launch：这次启动另要的（GRANTS、SECRETS 里的名字）；不是智能体程序的进程用 PLAIN。"""
    _check_layout(inst, protected, launch)
    rd = []
    for entry in READ_ALLOWLIST:
        if entry.get("keychain") and not inst.keychain:
            continue
        paths = program_files() if entry["path"] == "PROGRAM_FILES" else [entry["path"]]
        rd += [f'({entry["kind"]} {q(path)})' for path in paths]
    # 尝试目录、状态目录、主目录的各级上级目录只放行"元数据"（能看到它存在、能沿路径走下去），
    # 不放行列目录和读内容。工作目录在主目录之下，不放这条就走不到工作目录。
    # 风险：实例能确认这几个上级目录本身存在、看到它们的权限和时间，看不到里面有什么。
    metadata_paths = sorted(
        set(ancestors(inst.attempt_dir) + ancestors(inst.state_dir) + ancestors(HOME)
            + (ancestors(inst.login_dir) if _login(launch) else []))
    )
    fixed = fixed_settings(inst)
    lines = [
        "(version 1)",
        "(allow default)",
        # ---- 读
        "(deny file-read* " + " ".join(f"(subpath {q(r)})" for r in READ_DENY_ROOTS) + ")",
        "(allow file-read-metadata " + " ".join(f"(literal {q(p)})" for p in metadata_paths) + ")",
        "(allow file-read* " + " ".join(rd) + ")",
        f"(allow file-read* (subpath {q(str(inst.attempt_dir))}) (subpath {q(str(inst.state_dir))}))",
        # ---- 写
        "(deny file-write*)",
        f"(allow file-write* (subpath {q(str(inst.write_zone))}) (subpath {q(str(inst.state_dir))}))",
        *([f"(deny file-write* {' '.join(f'(literal {q(str(p))})' for p in fixed)})"] if fixed else []),
        # 写放行几个设备文件：命令把输出丢进 /dev/null、读写终端、经 /dev/fd 传管道都要用；
        # 它们不是存储，写进去的东西不留存。
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty")'
        ' (literal "/dev/dtracehelper") (regex #"^/dev/ttys[0-9]+$") (regex #"^/dev/fd/"))',
        # ---- 堵住"让沙箱外的进程替自己做事"的通道
        "(deny appleevent-send)",
        "(deny lsopen)",
        # 系统服务默认拒绝，只放行 MACH_SERVICES_ALLOWLIST（剪贴板、通讯录、日历、照片、提醒事项、
        # 定位、启动应用、偏好设置等服务都在拒绝之列）。
        "(deny mach-lookup)",
        *(f'(allow mach-lookup (global-name {q(m["name"])}))' for m in MACH_SERVICES_ALLOWLIST
          if inst.keychain or not m.get("keychain")),
        # 信号只能发给同一个沙箱里的进程（这个实例自己和它的子孙进程，包括另开会话的）。否则一句
        # `pkill python` 就能杀掉内核的总控（时长上限和超时随之失效）或用户的其他程序（#24 实测能）。
        # 内核从沙箱外终止实例不受这条约束。另一个实例即使规则文本相同，也是另一个沙箱，发不过去。
        # 放行同一沙箱的风险：实例的子孙进程之间可以互相终止，只影响这个实例自己。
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


def _launch_rules(inst: Instance, launch: Launch) -> list[str]:
    """The rules of what this launch names: its login files (readable and writable: a refreshed login must be written
    back, or the server revokes it, #95), then its grants in GRANTS order."""
    login = _login(launch)
    files = (login.login, *login.locks) if login else ()
    grants = [g for name, g in GRANTS.items() if name in launch.grants]
    domains = [d for g in grants for d in g.preferences]
    return [
        *([f"(allow file-read* file-write* {' '.join(f'(literal {q(str(inst.login_dir / n))})' for n in files)})"]
          if files else []),
        *(f"(allow mach-lookup {' '.join(f'(global-name {q(m)})' for m in g.services)})" for g in grants if g.services),
        *(["(deny user-preference-write)", "(deny user-preference-read)",
           "(allow user-preference-read " + " ".join(f"(preference-domain {q(d)})" for d in domains) + ")"]
          if domains else []),
    ]


def _covers(a: Path, b: Path) -> bool:
    return a == b or a in b.parents


def checked_read(value, sia_home: Path) -> tuple[Path, ...]:
    """内核配置 sandbox_read：Linux 的实例另外读得到的目录或文件。写得不对抛 ConfigError。"""
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise ConfigError("SIA 没有启动：内核配置里的 sandbox_read 要写成一串绝对路径，例如 [\"/opt/node\"]。")
    out = []
    for text in value:
        p = Path(text)
        if not p.is_absolute() or str(p) != text or os.path.realpath(p) != text or not p.exists():
            raise ConfigError(f"SIA 没有启动：内核配置 sandbox_read 里的 {text} 要是存在的、规整的绝对路径"
                              "（不经过符号链接，不含 ..）。")
        home_like = any(_covers(p, Path(x)) for x in (HOME, sia_home, KERNEL_CODE_DIR))
        if home_like or _covers(sia_home, p) or any(_covers(Path(x), p) or _covers(p, Path(x)) for x in NEVER_READ):
            raise ConfigError(f"SIA 没有启动：内核配置 sandbox_read 里不许写 {text}：它是（或者含着）主目录、"
                              "SIA 的主目录、登录或系统运行时的位置，智能体不许读。")
        out.append(p)
    return tuple(out)


def python_roots() -> list[Path]:
    """内核自己的 Python 装在系统目录之外时，要挂进沙箱的目录。"""
    out = []
    for text in (sys.prefix, sys.base_prefix):
        p = Path(os.path.realpath(text))
        if any(_covers(Path(x), p) for x in LINUX_SYSTEM) or p in out:
            continue
        if any(_covers(p, x) for x in (HOME, KERNEL_CODE_DIR)):
            raise ConfigError(f"SIA 没有启动：它用的 Python 装在 {p}，把这里给智能体看会连主目录一起给出去。"
                              "请用系统自带的 python3 运行 SIA。")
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
    return [sys.executable, "-I", "-S", "-c", NO_CORE_BOOT, *argv]


def require_bwrap() -> None:
    if not os.access(BWRAP, os.X_OK):
        raise ConfigError(f"SIA 没有启动：找不到沙箱程序 {BWRAP}。智能体只在沙箱里运行，请先装好 bubblewrap。")


def bwrap_argv(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (), cwd: Path | None = None,
               launch: Launch = PLAIN) -> list[str]:
    """Linux：这个实例的 bwrap 命令。挂载按先后：只读的现场在前，可写的区在后，不然可写的会被盖成只读。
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
            raise ValueError(f"写入区是一个符号链接：{inst.write_zone}")
        args += ["--bind", str(inst.write_zone), str(inst.write_zone)]
    return [BWRAP, *args, "--chdir", str(cwd or inst.write_zone), "--", *no_core(argv)]


def _linux_env(inst: Instance, launch: Launch) -> dict[str, str]:
    """Linux 的环境：没有代理（沙箱里没有网络），没有 gh 的登录。A launch with a way out (Launch.egress) gets the
    boot's port in its own sandbox as its proxy, and what macOS gives every instance of that program: its own temp
    folder, no self-update, no traffic it does not need (which the relay would refuse anyway)."""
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
        **({"HTTPS_PROXY": way_out, "HTTP_PROXY": way_out, "NO_PROXY": "localhost,127.0.0.1,::1",
            "CLAUDE_CODE_TMPDIR": str(inst.tmp), "DISABLE_AUTOUPDATER": "1",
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
        # Claude Code 默认把命令输出等临时文件放在共享的 /tmp/claude-<uid>（其他会话也在用，
        # 沙箱里不可读）；改到实例自己的临时目录。
        "CLAUDE_CODE_TMPDIR": str(inst.tmp),
        "PATH": f"{inst.bin}:{BASE_PATH}",
        "USER": os.environ.get("USER", HOME.name),
        "LOGNAME": os.environ.get("USER", HOME.name),
        "SHELL": "/bin/zsh",
        "LANG": "en_US.UTF-8",
        # 故意不设 CLAUDE_CONFIG_DIR：实例独立的配置目录就是假主目录里的 .claude（每个实例的
        # HOME 不同）。实测显式设了 CLAUDE_CONFIG_DIR 后，Claude Code 改去钥匙串里找另一个名字的
        # 登录条目，结果 loggedIn: false，无法登录（ADR-0006，任务单 #23）。
        # gh：读真实的登录配置（只读放行），不更新检查、不弹交互提示（写不了也不该写那里）。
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


_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _remove_tree(dir_fd: int, name: str) -> None:
    """Remove the directory dir_fd/name and everything under it, following no link: each directory is opened from its
    parent's descriptor with O_NOFOLLOW, and a link is removed as itself. What shutil.rmtree(name, dir_fd=...) does from
    Python 3.11, here for 3.10 too. A name that is a link or not a directory raises OSError and nothing is removed, as
    rmtree does.

    Each directory is listed once (linear in the tree), and at most two descriptors are open whatever the depth: the
    walk holds only the directory it is in, and climbs back through ".." only after checking that it is the directory
    it came down from (device and inode); if the tree was moved meanwhile it stops with OSError. No recursion, so a
    deep tree an instance made exhausts neither the stack nor the descriptors."""
    fd = os.open(name, _DIRECTORY, dir_fd=dir_fd)
    try:
        # one frame per level from the top: its name in its parent, its identity, its subdirectories still to remove
        stack = [(name, _identity(fd), _files_removed(fd))]
        while stack:
            here, _, pending = stack[-1]
            if pending:
                sub = pending.pop()
                child = os.open(sub, _DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
                stack.append((sub, _identity(fd), _files_removed(fd)))
                continue
            stack.pop()
            if not stack:
                os.close(fd)
                fd = -1
                os.rmdir(here, dir_fd=dir_fd)
                break
            parent = os.open("..", _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = parent
            if _identity(fd) != stack[-1][1]:
                raise OSError(errno.ESTALE, "the tree being removed was moved; stopped")
            os.rmdir(here, dir_fd=fd)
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
            os.unlink(entry, dir_fd=fd)
    return [entry for entry, is_dir in listed if is_dir]


def _clear(d: int, keep: set[tuple[str, ...]], at: tuple[str, ...] = ()) -> None:
    """Remove everything in the directory d except the kept paths (parts under the state directory) and the
    directories on the way to them. A link is removed itself; a directory is entered only through _at."""
    for name in os.listdir(d):
        here = (*at, name)
        if here in keep:
            continue
        is_dir = stat.S_ISDIR(os.stat(name, dir_fd=d, follow_symlinks=False).st_mode)
        if is_dir and any(k[:len(here)] == here for k in keep):
            sub = _at(d, (name,), make=False)
            try:
                _clear(sub, keep, here)
            finally:
                os.close(sub)
        elif is_dir:
            _remove_tree(d, name)
        else:
            os.unlink(name, dir_fd=d)


def prepare_state(inst: Instance, protected: tuple[Path, ...] = (), launch: Launch = PLAIN) -> None:
    """新建实例的假主目录与临时目录。新启动时已有的一律清掉，保证是全新的。

    恢复会话时 launch.keep 是那个会话的记录（适配按程序挑出来的，例如 .claude/projects/<工作目录>/<编号>.jsonl
    及同名目录），只保留它们，其余照样清掉重建；所以实例上一轮改过的设置、记忆文件、shell 与 git 配置、
    其他会话都带不进下一轮。然后写 launch.files，链接 launch 要的登录文件。每一处写入都经 _at、_put，
    不跟着链接走（续会话留下的目录里可能有实例放的链接）。

    先检查布局再删除：state_dir 传错（例如指向主目录或内核位置）时，在删除之前就拒绝。"""
    _check_layout(inst, protected, launch)
    login = _login(launch)
    inst.state_dir.parent.mkdir(parents=True, exist_ok=True)
    parent = os.open(inst.state_dir.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        keep = {(inst.home.name, *Path(rel).parts) for rel in launch.keep}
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
        root = _at(parent, (inst.state_dir.name,))
    finally:
        os.close(parent)
    home = inst.home.name
    try:
        for made in ((inst.tmp.name,), (inst.bin.name,), (home, "Library"), (home, ".claude")):
            os.close(_at(root, made))
        for name in PYTHON_NAMES:
            _put(root, f"{inst.bin.name}/{name}", link=Path(os.path.realpath(PYTHON) if SYSTEM == "linux" else PYTHON))
        # 钥匙串的查找路径取自 HOME，所以把真实钥匙串目录接进假主目录（只读放行见清单）。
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
        if login:  # links to the program's own login: the instance reaches only these files of its login directory
            inst.login_dir.mkdir(parents=True, exist_ok=True)
            for name in (login.login, *login.locks):
                _put(root, f"{home}/{login.at}/{name}", link=inst.login_dir / name)
    finally:
        os.close(root)


ADOPTED = "adopted"
# A login file is a few KB; anything bigger is not one and is not moved.
LOGIN_MAX_BYTES = 1 << 20


def store_cleaned(login_dir: Path, secret: Secret) -> list[str]:
    """In a program's login directory, remove each of the names an instance may write (the secret's login file and
    its locks) that is not a regular file: a link, a pipe, an empty directory. Only the name goes; nothing it points to
    is touched. Returns the names removed. Left in place, a link there would be followed outside the sandbox (a login
    check, or the person logging in again)."""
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
        return None if e.errno == errno.ELOOP else f"打不开（{e.strerror}）"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "不是普通文件"
        if st.st_nlink != 1:
            return "还有别的名字（硬链接）"
        chunks, size = [], 0
        while size <= LOGIN_MAX_BYTES and (chunk := os.read(fd, LOGIN_MAX_BYTES + 1 - size)):
            chunks.append(chunk)
            size += len(chunk)
        return f"超过 {LOGIN_MAX_BYTES} 字节" if size > LOGIN_MAX_BYTES else b"".join(chunks)
    finally:
        os.close(fd)


def adopt_login(inst: Instance, launch: Launch) -> str:
    """调用结束后：程序刷新登录时如果没有写进链接、而是换成了自己的新文件，就把它存回它的登录目录
    （先写临时文件再改名），实例里的换回链接。存回了返回 ADOPTED；没什么要存回的（还是链接，或者没有，或者这次启动
    不链接登录文件）返回 ""；不肯存回时返回原因：什么都不搬、实例那边什么都不删。内核只搬字节，不读里面的内容。

    This runs outside the sandbox, on a home the instance wrote, so it follows no link anywhere: from the state
    directory's parent (the Kernel's) down to the login file's directory, each directory is opened relative to the one
    before and refused if it is a link; the file must be a regular file with no other name and at most LOGIN_MAX_BYTES.
    Reading, deleting and linking go through the descriptor of that directory: if a name is swapped afterwards, what is
    touched is still the instance's own directory. A login directory holding anything but regular files under the names
    the instance may write is cleaned first (store_cleaned) and nothing is adopted."""
    _checked(inst, launch)
    login = _login(launch)
    if not login:
        return ""
    removed = store_cleaned(inst.login_dir, login)
    if removed:
        return f"登录目录里的 {'、'.join(removed)} 不是普通文件，删掉了这个名字；这次不存回登录"
    try:
        home = _open_dirs(inst.state_dir.parent, (inst.home / login.at).relative_to(inst.state_dir.parent).parts)
    except OSError:
        return f"实例的 {login.at}（或它上面的某一级）不是它自己家里的目录；这次不存回登录"
    if home is None:
        return ""
    try:
        data = _read_regular(home, login.login)
        if data is None:
            return ""
        if isinstance(data, str):
            return f"实例的 {login.at}/{login.login} {data}；这次不存回登录"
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
KEYCHAIN_OFF = "给 SIA 存 Claude Code 的专用登录（#22）"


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


# ---------------------------------------------------------------- the way out of the Linux sandbox (ADR-0039)
# Inside the sandbox a launch with a way out (Launch.egress) runs behind agents.EGRESS_BOOT, which listens on
# EGRESS_PORT there and joins each connection to EGRESS_SOCKET in the instance's state folder. serving_egress serves
# that socket from outside for the length of the start (kernel/egress.py): CONNECT to the program's hosts on 443 only.
EGRESS_SOCKET = "egress.sock"
EGRESS_PORT = 8766


@contextlib.contextmanager
def serving_egress(inst: Instance, launch: Launch):
    """The egress relay of one start, for a launch with a way out (and nothing for any other): the hosts of the
    instance's program family alone (supply.Program.egress), through the proxy the Kernel config names (or directly
    without one). Yields the relay (None without one); it is stopped, and its socket removed, when the start ends."""
    if not launch.egress:
        yield None
        return
    _checked(inst, launch)
    proxy = _network.proxy
    relay = egress.Relay(supply.program(inst.program).egress, (proxy.host, proxy.port) if proxy else None)
    try:
        relay.start(str(inst.state_dir / EGRESS_SOCKET))
    except OSError as e:
        raise ConfigError(f"SIA did not start the call: its way out of the sandbox did not open ({e}). Put the SIA "
                          "home in a shorter path if it says the path is too long.") from None
    try:
        yield relay
    finally:
        relay.stop()


def sandbox_problem() -> str:
    """Why instances cannot be sandboxed on this machine, for `sia doctor` and, on Linux, before every Run
    (require_sandbox): "" when a program that does nothing runs in the sandbox program (sandbox-exec on macOS; on
    Linux bwrap, with the same namespaces and flags an instance gets)."""
    tmp = None
    try:
        require_supported_system()
        if SYSTEM == "linux":
            if not os.access(BWRAP, os.X_OK):
                return f"there is no sandbox program at {BWRAP} (bubblewrap)"
            tmp = Path(tempfile.mkdtemp(prefix="sia-probe-"))
            argv = [BWRAP, *bwrap_base(tmp), "--", "true"]  # found on the Kernel's PATH, inside the system folders
        else:
            argv = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"]
        p = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except ConfigError as e:
        return str(e)
    except (OSError, subprocess.TimeoutExpired) as e:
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
        return "Install bubblewrap (Debian and Ubuntu: sudo apt-get install bubblewrap). SIA runs agents only inside it."
    try:
        restricted = Path(APPARMOR_RULE).read_text().strip() == "1"
    except OSError:
        restricted = False
    if restricted:
        return APPARMOR_FIX
    return ("bubblewrap needs unprivileged user namespaces. Inside a container (Docker, Podman, most CI) it cannot "
            "make them and SIA runs no agent outside it: run SIA on the machine itself or in a virtual machine. "
            "Elsewhere, check that user namespaces are on (sysctl user.max_user_namespaces is above 0).")


_sandbox_started: set[str] = set()


def require_sandbox() -> None:
    """Linux, before a Run: refuse, with the fix, when bwrap cannot start a sandbox here (not installed, or stopped by
    the system: Ubuntu's AppArmor rule, a container). Once it has started, this process does not ask again."""
    if BWRAP in _sandbox_started:
        return
    if why := sandbox_problem():
        raise ConfigError(f"SIA did not start: agents run only in the sandbox, and {why}.\n{sandbox_fix()}")
    _sandbox_started.add(BWRAP)


def python_problem() -> str:
    """Why the Python running the Kernel cannot run inside the sandbox (orchestration, checks and SIA's own commands
    run on it there): "" when it can. On macOS its folders must not be ones the sandbox hides (a home folder's
    pyenv, uv or conda); on Linux python_roots says."""
    if SYSTEM == "linux":
        try:
            python_roots()
        except ConfigError as e:
            return str(e)
        return ""
    inside = [p for p in {os.path.realpath(x) for x in (sys.prefix, sys.base_prefix, PYTHON)} if hidden(p)]
    return f"it is installed in {sorted(inside)[0]}, which the sandbox cannot read" if inside else ""


def require_supported_system() -> None:
    if SYSTEM not in ("darwin", "linux"):
        raise ConfigError(f"SIA 还不能在这个系统上跑（{SYSTEM}）")


def sandboxed_argv(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (),
                   cwd: Path | None = None, launch: Launch = PLAIN) -> list[str]:
    """cwd：在沙箱里的当前目录，只有 Linux 用得上（macOS 上由起进程时的 cwd 定）；不写就是写入区。"""
    require_supported_system()
    if SYSTEM == "linux":
        return bwrap_argv(inst, argv, protected, cwd, launch)
    return ["/usr/bin/sandbox-exec", "-p", build_profile(inst, protected, launch), *argv]


def run_sandboxed(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (),
                  cwd: Path | None = None, timeout: float = 60, launch: Launch = PLAIN) -> subprocess.CompletedProcess:
    """在实例的沙箱和环境里运行任意命令（供篡改测试直接使用）；launch 是要照着放行的那种程序的一次启动。
    Its stdin, if it has one, goes to the command; a launch with a way out has its egress relay served meanwhile."""
    if not inst.home.exists():
        prepare_state(inst, protected, launch)
    given = {"stdin": subprocess.DEVNULL} if launch.stdin is None else {"input": launch.stdin}
    with serving_egress(inst, launch):
        return subprocess.run(
            sandboxed_argv(inst, argv, protected, cwd, launch), env=build_env(inst, launch),
            cwd=str(cwd or inst.write_zone), capture_output=True, text=True, timeout=timeout, **given,
        )


# ---------------------------------------------------------------- 远程检查连出去的那一下（ADR-0030 第 5 节）

SSH = "/usr/bin/ssh"


def ssh_argv(host: str, command: str) -> list[str]:
    """host 只能是 ~/.ssh/config 里的别名（candidate_checks.remote_checks 查过）。不问口令、主机指纹必须认得、什么都不转发。"""
    options = ("BatchMode=yes", "StrictHostKeyChecking=yes", "ConnectTimeout=15", "ServerAliveInterval=15",
               "ServerAliveCountMax=4", "ForwardAgent=no", "ForwardX11=no", "ClearAllForwardings=yes",
               "PermitLocalCommand=no", "ControlMaster=no", "ControlPath=none")
    return [SSH, "-T", *(x for o in options for x in ("-o", o)), "--", host, command]


def start_ssh(host: str, command: str) -> subprocess.Popen:
    """在沙箱外起 ssh：用的是用户的登录，所以只有内核自己写死的命令能到这里。环境从零写。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(HOME), "LANG": "C.UTF-8"}
    if os.environ.get("SSH_AUTH_SOCK"):
        env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    return subprocess.Popen(ssh_argv(host, command), env=env, cwd="/", bufsize=0, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def usd_arg(amount) -> str:
    """命令行里的金额：原样写出，不四舍五入（四舍五入可能比剩余额度多一点点）。"""
    return format(Decimal(str(amount)), "f")


SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|ses_[0-9A-Za-z]{8,64}")


def checked_session_id(s: str) -> str:
    """会话编号只接受 UUID 格式，或 OpenCode 的 ses_…（它会进命令行和文件名），否则拒绝。"""
    if not SESSION_ID.fullmatch(s):
        raise ValueError(f"会话编号格式不对：{s!r}")
    return s
