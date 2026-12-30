"""The agent programs the Kernel can run, and the supplier each one belongs to (protected Kernel).

The one table of them: which supplier a program counts as, what a person calls it, whether its calls report dollars,
and the facts about it the Kernel decides with. Everything else asks `program(name)`. What only a program's adapter can
read (its set-up, its stored login, its caps) the adapter answers, the same way for every supplier
(kernel/agents.py: `Adapter.unready`, `Adapter.capped`). Imports nothing from the Kernel: it is the lowest layer.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Program:
    name: str          # as the Kernel config's agent names it
    family: str        # the supplier's own program: its instance state (sandbox rules, CODEX_HOME), plan and quota
    plain: str         # the program, as a person reads it
    family_plain: str  # the supplier's plan, as a person reads it
    dollars: bool      # its calls report dollars; the others report only time and tokens
    # Whether it runs on Linux: YES; EXPERIMENTAL, only where the Kernel config opts in ("linux": {"experimental":
    # [name]}): built for Linux but not yet proven on a real Linux machine (ADR-0039); NO (Codex is not set up there).
    linux: str
    # Its command line limits an instance to a list of tools (launcher.TOOLS_BY_ROLE): the keeper, which may only read
    # and write its own review, runs on no other program.
    limits_tools: bool
    settings: str = ""  # the top-level section of the Kernel config its adapter reads, if any
    fake: bool = False  # a test program (kernel/fake_agent.py): it holds no login and loads no plugin copy
    # Where launcher.find looks for it, after the Kernel config's "tools" and before PATH: its command's name, and the
    # places its own installer puts it ("~" is the home folder). Empty for a program whose config names its binary.
    command: str = ""
    known: tuple[str, ...] = ()
    # Its file reader opens a path as it is: the live records show it reading a file whose parent folders the sandbox
    # closes. Unknown or not so (Cursor's resolves the path first): a file it is told to read must also resolve.
    opens_paths: bool = False
    login: str = ""  # the `sia` command that stores SIA's own login for it, if there is one
    install: str = ""  # how a person installs it where `known` looks first
    whose: str = ""  # said next to that, when the name alone would lead a person to another program
    # Linux: the hosts its instances may reach through the Kernel's egress relay (kernel/egress.py, ADR-0039), by name,
    # over TLS on port 443 only. The one list for a program; what a person names for a project's packages is apart
    # (projects.packages). Empty: none.
    egress: tuple[str, ...] = ()
    # A program that works with a model through the Kernel's gateway: what `sia <login>` says a person needs for it, the
    # address when it can work with one service alone, and the models that Enter takes there, one after the other until one answers.
    needs: tuple[str, ...] = ()
    service: str = ""
    models: tuple[str, ...] = ()
    own_models: bool = False  # it works only with the models that it knows by itself, and its service may have others


YES, EXPERIMENTAL, NO = "yes", "experimental", "no"  # Program.linux
_CLAUDE = Program("claude-code", "claude-code", "Claude Code", "Claude", True, linux=EXPERIMENTAL, limits_tools=True,
                  command="claude", known=("~/.local/bin/claude",), login="claude-login",  # the native installer's
                  opens_paths=True,
                  install="curl -fsSL https://claude.ai/install.sh | bash",
                  egress=("api.anthropic.com",))  # the Claude API; its sign-in hosts are used outside the sandbox
_CODEX = Program("codex", "codex", "Codex", "Codex", False, linux=NO, limits_tools=False, command="codex",
                 opens_paths=True,
                 known=("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",))
_OPENCODE = Program("opencode", "opencode", "OpenCode", "OpenCode", False, linux=YES, limits_tools=False,
                    settings="opencode")
# MiniMax Code's CLI, run headless. Which Node.js, program file, data directory and model it uses are in the Kernel
# config's "mcode": no place is known here, and the program needs a Node.js the sandbox can read. macOS only for now.
_MCODE = Program("mcode", "mcode", "MiniMax Code", "MiniMax", False, linux=NO, limits_tools=False,
                 settings="mcode", login="mcode-login",
                 install="see https://agent.minimax.cn/docs/cli/quick-start, and install it outside /Users, /Volumes "
                         "and the temp folders, where the sandbox can read it")
# Cursor's own agent (cursor-agent), run headless: its model requests go through the Kernel's gateway to the endpoint the
# Kernel config's "cursor" names, with the key from the file it names. The program is the unified build, one native file
# called agent-host, which cursor-agent links to. Cursor's older command line has the name cursor-agent too, but it is a
# script with its own Node.js, takes other options and asks for a Cursor login, so agent-host is looked for first.
# On Linux, measured 2026-12-25 (grok 2.0.25, Ubuntu 22.04, bubblewrap 0.6.1): tests/test_live_cursor.py passes in the
# sandbox as it is.
_CURSOR = Program("cursor", "cursor", "Cursor", "Cursor", False, linux=YES, limits_tools=False,
                  settings="cursor", login="cursor-login", command="cursor-agent",
                  known=("~/.local/bin/agent-host", "~/.local/bin/cursor-agent"),
                  install="curl -fsSL https://x.ai/cli/unified/install.sh | bash",
                  whose="This program comes from x.ai and calls itself grok. The Cursor program that cursor.com installs is "
                        "another one, and SIA cannot use it.",
                  needs=("Cursor does the work with a model that you choose. You need no Cursor account. You need a model service that",
                         "takes OpenAI's \"chat completions\" requests, and three things from it: its base URL, the name of a model, an API key."))
# Google's Antigravity for the command line (agy), run headless with a Gemini API key: its model requests go through the Kernel's
# gateway to Google's Gemini service (ADR-0053). A Google account is no way in here: that login lies in the keychain, which
# no instance of this program may read, and Google lets no other program use it.
_ANTIGRAVITY = Program("antigravity", "antigravity", "Antigravity", "Gemini", False, linux=EXPERIMENTAL, limits_tools=False,
                       settings="antigravity", login="antigravity-login", command="agy", known=("~/.local/bin/agy",),
                       install="curl -fsSL https://antigravity.google/cli/install.sh | bash",
                       whose="This is Google's Antigravity for the command line, called agy. The Antigravity app does not bring it.",
                       needs=("Antigravity does the work with one of Google's Gemini models. You need no Antigravity account. You need a Gemini",
                              "API key with billing, from https://aistudio.google.com/apikey. You then pay Google for what you use.",
                              "A key without billing is not enough to work with. It costs nothing, but Google allows it few requests a day, and one",
                              "small Run can need more. Google may also use what is sent with it to improve its products."),
                       service="https://generativelanguage.googleapis.com", own_models=True,
                       models=("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash"))
# The test programs count as the supplier they imitate, and run anywhere.
PROGRAMS = {p.name: p for p in (
    _CLAUDE, _CODEX, _OPENCODE, _MCODE, _CURSOR, _ANTIGRAVITY,
    replace(_CLAUDE, name="fake", plain="fake Claude", linux=YES, fake=True, egress=()),
    replace(_CODEX, name="fake-codex", plain="fake Codex", linux=YES, fake=True),
    replace(_OPENCODE, name="fake-opencode", plain="fake OpenCode", settings="", fake=True, opens_paths=True),
)}
SETTINGS = tuple(sorted({p.settings for p in PROGRAMS.values() if p.settings}))
# The programs `sia init` and `sia start` can put in a new home's one slot; the first one unless the person names another.
STARTERS = (_CURSOR.name, _CLAUDE.name, _ANTIGRAVITY.name)
FIRST = STARTERS[0]
LOGINS = {p.login: p.name for p in PROGRAMS.values() if p.login and not p.fake}  # the `sia` command: whose login it stores


def program(name: str) -> Program:
    """agents.from_config refuses a config naming any other program, so an unknown name here is a bug: it raises."""
    if name not in PROGRAMS:
        raise LookupError(f"{name!r} is no program the Kernel knows (kernel/supply.py PROGRAMS: "
                          f"{', '.join(PROGRAMS)})")
    return PROGRAMS[name]


def needs_keychain(programs) -> bool:
    """Whether instances of these programs may read the macOS keychain: only a Claude Code instance has anything to
    read there (its own login, until the Kernel holds one of its own, #22), and the keychain also holds the owner's
    GitHub login (ADR-0010). A home whose seats are other programs gives its instances none of it."""
    return any(program(p).family == "claude-code" for p in programs if p in PROGRAMS)
