"""内核侧启动器：用 macOS sandbox-exec 以写死的参数启动 Claude Code。

本文件属于受保护的内核（ADR-0006、ADR-0007）。启动参数（包括模型）和读写放行清单
只在这里定义；SIA 可改部分和智能体实例都改不到它（由下面的沙箱规则落实）。

一个实例能碰到的位置：
- 本次尝试目录（attempt_dir）：可读。其中 impl/ 是实现区，review/ 是把关区；
  动手方只能写 impl/，把关方只能写 review/。
- 实例状态目录（state_dir）：每次启动由内核新建，放实例的假主目录和临时目录，
  可读写，用完即弃，不跨启动保留。
- 放行清单 READ_ALLOWLIST 里的路径：只读。
主目录、其他用户目录、外接卷、系统临时目录一律不可读；以上之外的位置一律不可写。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

HOME = Path(os.path.realpath(Path.home()))
KERNEL_CODE_DIR = Path(os.path.realpath(Path(__file__).parent))

# ---------------------------------------------------------------- 启动参数（写死）

CLAUDE_LINK = HOME / ".local/bin/claude"

ROLES = ("implementer", "reviewer")

# 编排方案（SIA 可改部分）也作为一个沙箱进程运行：它只决定"下一步让谁做什么"，
# 能读本次尝试目录，只能写自己的状态目录，碰不到内核存储（任务单 #12）。
ORCHESTRATOR = "orchestrator"

# 动手方与把关方用不同的模型档位（规格 #1 "降低同模型盲点"第 5 条）。
MODELS = {
    "implementer": "sonnet",
    "reviewer": "opus",
}

# 实例只能用这些内置工具；不加载任何 MCP 服务器；只读"user"层设置（即每次新建的
# 假主目录里的设置，内容由内核写），忽略工作目录里的 project/local 设置，
# 所以实例在自己的区域里放设置文件改不了下次启动的参数。
# Skill 与 Agent 供 mattpocock-skills 的工作流使用（技能本身、以及 code-review 等技能派出的
# 子智能体）；子智能体与主实例在同一进程里，受同一个沙箱约束。
ALLOWED_TOOLS = "Bash Read Edit Write Glob Grep Skill Agent"

# 实例加载的插件（用户本人要求两个实例都装 mattpocock-skills）。只以 --plugin-dir 按会话加载
# 这一个版本目录，不读用户的 Claude 配置目录里的其他东西（插件登记表、设置、会话记录等）。
PLUGIN_DIRS = (
    HOME / ".claude/plugins/cache/mattpocock/mattpocock-skills/1.3.2",
)

# 进程环境从零构造，不继承调用方的环境变量（调用方环境里可能有桌面应用的通信
# 套接字和令牌等）。
BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"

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

# 读：在上面被拒绝的根里额外放行的路径。每一条都写明为什么必须放、有什么风险，
# 增删必须同步更新 ADR-0006。（本次尝试目录与实例状态目录按次放行，不在此列。）
READ_ALLOWLIST = (
    {
        "path": "CLAUDE_BINARY",  # 启动时解析为 ~/.local/bin/claude 指向的那一个版本文件
        "kind": "literal",
        "why": "Claude Code 本体是装在主目录下的一个可执行文件，不放行就无法启动。",
        "risk": "只放行这一个文件（只读）；实例能读到 Claude Code 程序本身，不含用户数据。",
    },
    *({
        "path": str(d),
        "kind": "subpath",
        "why": "mattpocock-skills 插件（1.3.2）的技能文件装在用户的 Claude 配置目录下；"
               "实例要加载并使用这些技能，必须能读这个版本目录。",
        "risk": "只读、只放这一个版本目录。里面是公开发布的插件内容（技能说明、脚本、"
                "node_modules），不含用户数据；实例改不了它。用户本人若升级或改动插件，"
                "实例下次启动就用新内容，内核不做校验。",
    } for d in PLUGIN_DIRS),
    {
        "path": str(HOME / "Library/Keychains"),
        "kind": "subpath",
        "why": "Claude Code 的登录凭据存在用户的登录钥匙串里，钥匙串文件在这个目录；"
               "不放行就无法登录认证。",
        "risk": "实例可以用 security 命令读出 Claude Code 自己的登录凭据，以及其他"
                "允许 security 命令免确认读取的钥匙串条目；还能列出所有条目的名称"
                "（服务名、账户名），这属于工作目录外的私人信息。只读，不能改写。"
                "可改用 CLAUDE_CODE_OAUTH_TOKEN 方式（需用户本人运行一次 "
                "claude setup-token）去掉这一条。",
    },
)

# 网络：实例可以联网（规格 #1"联网"一节），但本机上的端口一律不许连（本机服务在沙箱外运行，
# 连上它们就等于让沙箱外的进程替自己做事），只放行下面这一个。
NETWORK_ALLOWLIST = (
    {
        "remote": "localhost:7890",
        "proxy_url": "http://127.0.0.1:7890",
        "why": "本机上网经过 127.0.0.1:7890 的本地代理（系统代理设置即此）；不经代理时 Anthropic "
               "返回 403 network_edge_blocked，Claude Code 无法工作。",
        "risk": "实例能经这个代理访问任意外网地址（本来就允许联网）；如果代理软件在同一端口上"
                "还提供管理接口，实例也能碰到它。其他本机端口（包括代理的 7891 SOCKS 端口和"
                "可能的管理端口）仍然不通。",
    },
)
PROXY_URL = NETWORK_ALLOWLIST[0]["proxy_url"]

def _ancestors(p: Path) -> list[str]:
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


def _q(s: str) -> str:
    return json.dumps(s)  # SBPL 字符串字面量与 JSON 字符串兼容（转义引号与反斜杠）


def claude_binary() -> Path:
    return Path(os.path.realpath(CLAUDE_LINK))


def _check_layout(inst: Instance, protected: tuple[Path, ...]) -> None:
    if inst.role not in (*ROLES, ORCHESTRATOR):
        raise ValueError(f"未知角色：{inst.role}")
    for p in (inst.attempt_dir, inst.state_dir):
        if not p.is_absolute() or p != Path(os.path.realpath(p)):
            raise ValueError(f"路径必须是解析后的绝对路径：{p}")
    for allowed in (inst.attempt_dir, inst.state_dir):
        for prot in (KERNEL_CODE_DIR, *protected):
            if allowed == prot or prot in allowed.parents or allowed in prot.parents:
                raise ValueError(f"放行路径 {allowed} 与内核位置 {prot} 重叠")


def build_profile(inst: Instance, protected: tuple[Path, ...] = ()) -> str:
    """生成该实例的 SBPL 沙箱规则。protected：调用方声明的内核存储位置，只用于重叠检查。"""
    _check_layout(inst, protected)
    rd = []
    for entry in READ_ALLOWLIST:
        path = str(claude_binary()) if entry["path"] == "CLAUDE_BINARY" else entry["path"]
        rd.append(f'({entry["kind"]} {_q(path)})')
    # 尝试目录、状态目录、主目录的各级上级目录只放行"元数据"（能看到它存在、能沿路径走下去），
    # 不放行列目录和读内容。工作目录在主目录之下，不放这条就走不到工作目录。
    # 风险：实例能确认这几个上级目录本身存在、看到它们的权限和时间，看不到里面有什么。
    metadata_paths = sorted(
        set(_ancestors(inst.attempt_dir) + _ancestors(inst.state_dir) + _ancestors(HOME))
    )
    lines = [
        "(version 1)",
        "(allow default)",
        # ---- 读
        "(deny file-read* " + " ".join(f"(subpath {_q(r)})" for r in READ_DENY_ROOTS) + ")",
        "(allow file-read-metadata " + " ".join(f"(literal {_q(p)})" for p in metadata_paths) + ")",
        "(allow file-read* " + " ".join(rd) + ")",
        f"(allow file-read* (subpath {_q(str(inst.attempt_dir))}) (subpath {_q(str(inst.state_dir))}))",
        # ---- 写
        "(deny file-write*)",
        f"(allow file-write* (subpath {_q(str(inst.write_zone))}) (subpath {_q(str(inst.state_dir))}))",
        # 写放行几个设备文件：命令把输出丢进 /dev/null、读写终端、经 /dev/fd 传管道都要用；
        # 它们不是存储，写进去的东西不留存。
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty")'
        ' (literal "/dev/dtracehelper") (regex #"^/dev/ttys[0-9]+$") (regex #"^/dev/fd/"))',
        # ---- 堵住"让沙箱外的进程替自己做事"的通道
        "(deny appleevent-send)",
        "(deny lsopen)",
        # 剪贴板里常有用户私人内容（实测未加这条时沙箱内 pbpaste 能读到）。
        '(deny mach-lookup (global-name "com.apple.pasteboard.1"))',
        "(deny network-outbound (remote unix-socket))",
        # 唯一放行的 unix 套接字：系统域名解析服务。不放行就解析不了域名、上不了网；
        # 它只回答域名查询，不能替调用方运行命令或读文件。
        '(allow network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))',
        '(deny network-outbound (remote ip "localhost:*"))',
        *(f'(allow network-outbound (remote ip {_q(n["remote"])}))' for n in NETWORK_ALLOWLIST),
    ]
    return "\n".join(lines) + "\n"


def build_env(inst: Instance) -> dict[str, str]:
    return {
        "HOME": str(inst.home),
        "TMPDIR": str(inst.tmp) + "/",
        # Claude Code 默认把命令输出等临时文件放在共享的 /tmp/claude-<uid>（其他会话也在用，
        # 沙箱里不可读）；改到实例自己的临时目录。
        "CLAUDE_CODE_TMPDIR": str(inst.tmp),
        "PATH": BASE_PATH,
        "USER": os.environ.get("USER", HOME.name),
        "LOGNAME": os.environ.get("USER", HOME.name),
        "SHELL": "/bin/zsh",
        "LANG": "en_US.UTF-8",
        "HTTPS_PROXY": PROXY_URL,
        "HTTP_PROXY": PROXY_URL,
        "NO_PROXY": "localhost,127.0.0.1,::1,.local",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def prepare_state(inst: Instance, protected: tuple[Path, ...] = ()) -> None:
    """新建实例的假主目录与临时目录。已有的一律清掉，保证每次启动都是全新的。

    先检查布局再删除：state_dir 传错（例如指向主目录或内核位置）时，在删除之前就拒绝。"""
    _check_layout(inst, protected)
    if inst.state_dir.exists():
        shutil.rmtree(inst.state_dir)
    inst.tmp.mkdir(parents=True)
    (inst.home / "Library").mkdir(parents=True)
    # 钥匙串的查找路径取自 HOME，所以把真实钥匙串目录接进假主目录（只读放行见清单）。
    (inst.home / "Library/Keychains").symlink_to(HOME / "Library/Keychains")
    (inst.home / ".claude").mkdir()
    (inst.home / ".claude/settings.json").write_text("{}\n")


def sandboxed_argv(inst: Instance, argv: list[str], protected: tuple[Path, ...] = ()) -> list[str]:
    return ["/usr/bin/sandbox-exec", "-p", build_profile(inst, protected), *argv]


def run_sandboxed(inst: Instance, argv: list[str], protected: tuple[Path, ...] = (),
                  cwd: Path | None = None, timeout: float = 60) -> subprocess.CompletedProcess:
    """在与 Claude Code 实例完全相同的沙箱和环境里运行任意命令（供篡改测试直接使用）。"""
    if not inst.home.exists():
        prepare_state(inst, protected)
    return subprocess.run(
        sandboxed_argv(inst, argv, protected), env=build_env(inst),
        cwd=str(cwd or inst.write_zone), stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=timeout,
    )


def usd_arg(amount) -> str:
    """命令行里的金额：原样写出，不四舍五入（四舍五入可能比剩余额度多一点点）。"""
    return format(Decimal(str(amount)), "f")


def claude_argv(inst: Instance, prompt: str, max_budget_usd: Decimal | float) -> list[str]:
    """max_budget_usd：本次调用的单次预算，由内核取剩余额度传入；原样写出，不四舍五入。"""
    return [
        str(claude_binary()),
        "-p", prompt,
        "--output-format", "stream-json", "--verbose",
        "--model", MODELS[inst.role],
        "--max-budget-usd", usd_arg(max_budget_usd),
        "--permission-mode", "dontAsk",
        "--allowedTools", ALLOWED_TOOLS,
        "--setting-sources", "user",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--add-dir", str(inst.attempt_dir),
        *(a for d in PLUGIN_DIRS for a in ("--plugin-dir", str(d))),
    ]


def launch_claude(inst: Instance, prompt: str, max_budget_usd: float,
                  protected: tuple[Path, ...] = (), timeout: float = 600) -> dict:
    """以写死的参数在沙箱里无人值守地跑一次 Claude Code。

    返回最后的 result 事件（含花费、用量、回答），并在 _events 里附上全部事件
    （工具调用及其结果），供记录和检查用。"""
    prepare_state(inst, protected)
    proc = run_sandboxed(inst, claude_argv(inst, prompt, max_budget_usd), protected,
                         cwd=inst.write_zone, timeout=timeout)
    events = []
    for line in proc.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    finals = [e for e in events if e.get("type") == "result"]
    result = dict(finals[-1]) if finals else {"is_error": True, "result": None}
    result["_events"] = events
    result["_exit_code"] = proc.returncode
    result["_stderr"] = proc.stderr[-4000:]
    if result.get("result") is None:
        result["_stdout"] = proc.stdout[-4000:]
    return result
