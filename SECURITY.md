# Security model

SIA runs coding agents with no permission prompts. This page says what stands between those agents and your
machine and accounts, and what does not. Read it before you give SIA a repository or a login.

## Who holds what

- The Kernel runs as you, outside any sandbox. It holds the limits, the records, the version store and every
  push and merge. It is the code in `kernel/`, `bin/` and `guard/`.
- The page that `sia open` shows is SIA console, a separate program that also runs as you, outside any sandbox. SIA
  runs only the one commit named in its own code, and checks every file of it at each start. Agents cannot write its
  folder, `~/.sia-open`, or change which commit it is. A copy you name with `--console` is not checked. The page does
  what you can, so it answers only a browser that has its link, with a new key at each start. A program that you let
  control that browser, such as an AI that browses for you, can start work, answer and stop SIA there as you.
- In your own folder of a project the Kernel writes at your command only, such as `sia project first-commit` and `sia project
  bring`, and in two more cases. When a bring was cut off, as when the computer went off, it takes back what had come before it
  does anything else. And where nobody but SIA ever made a commit, or you said `sia project saves <name> yes`, it makes
  commits of what you changed there. That changes no file of yours. What is in a commit, agents can read. So a new file that can
  hold a secret by its name stays out, but SIA cannot see a secret inside another file.
- Agents run inside an operating-system sandbox that the Kernel builds for each call: `sandbox-exec` on macOS,
  bubblewrap (`bwrap`) on Linux.
- You, the owner, write the Kernel config, `$SIA_HOME/kernel/config.json`. Agents cannot reach it. Nothing an
  agent writes (an Order draft, SIA's own code, a Line package) can raise a limit or widen the sandbox, except a
  Kernel change that you approve through the Kernel Line, which is off by default.

## What the sandbox stops

- Reading your files. On macOS an agent cannot read `/Users` (all of your home folder included), `/Volumes`,
  `/private/tmp` or `/private/var/folders`, except a short list of paths named in `launcher.READ_ALLOWLIST`, each
  with its reason. Other system folders, `/var/tmp` among them, stay readable. On Linux it sees only the system
  folders, a few files in `/etc`, Python, the skill copies, its own program, the Run's workspace, its own state
  folder and the paths you list in `sandbox_read`.
- Writing anywhere but its own folder of the Run's workspace and its own state folder. The implementer cannot
  write the reviewer's folder, and no agent can write the Kernel store.
- Pushing or merging, once `sia claude-login` is stored. Runs have no push step; the Kernel pushes and merges
  after its own checks. Until that login is stored, agents hold your GitHub login (see below). In a home whose
  seats do not include Claude Code they never hold it: instances there read no keychain.
- Driving other programs: Apple events, opening apps, most system services and signals to processes outside
  the agent's own sandbox are denied on macOS.
- Your terminals. No agent, project check or new test of a changed Kernel can open a terminal of yours to read what you
  type, write on its screen or change it. The other checks of a changed Kernel run outside the sandbox, after you
  approved the change. Up to release 0.2.0 this was open on macOS. On Linux the sandbox has its own devices.
- Mounting. Nothing in the sandbox can lay a disk or file system over a folder of yours, or take one away. Up to
  release 0.2.0 this was open on macOS too, and such a mount could hide the Kernel store.
- Reaching this machine's own services. On macOS every local address is closed except the proxy's port and any
  proxy port you name in `program_env`, and so are IPv6 and unix sockets other than DNS. On Linux the sandbox
  has no network at all. The Kernel relays the model requests, and what a project's tests and agents ask of the package
  hosts that you named for it. It connects to no address of this machine or of your local network for them.
- Running past its limits. Each Run has a time cap and a backstop spend cap, each call a timeout, and the Kernel
  stops the Run when one trips. `sia stop` stops every Run at once.

## What it does not stop

These are classes of risk that remain. Each is a known trade, not an oversight.

- **What an agent can read, it can send.** On macOS agents reach the internet over IPv4 and other machines on
  your local network, because the sandbox cannot tell those addresses apart. They reach whatever your proxy
  forwards to. Name lookups stay open, and a lookup can carry data out. Assume anything inside a Run's workspace,
  and any secret an agent can read, can leave the machine. On Linux that holds for the agents and tests of a project
  after `sia project packages <name> yes`: they can send what they read to the hosts that you allowed.
- **A proxy that reaches back in.** The sandbox closes this machine's own addresses, but if your proxy forwards to
  them, agents reach local services through it. `sia doctor` reports it. The fix is on the proxy: make it refuse
  loopback and private destinations. Until then, a service of yours that asks for no password is open to agents. SIA's
  page asks for the key in its link: without it an agent gets the empty page. The one other port of SIA's own is the
  model relay of a call to OpenCode, Cursor or Antigravity. It asks for nothing on macOS, so whoever reaches it, an agent of
  another Run or any program of yours, can spend that call's model tokens up to its caps. It adds your model key to
  what it sends to the model service, never gives the key out, and starts nothing.
- **An agent can listen on a port (macOS).** It can answer on any free port of this machine, on every address, and
  look like a service of yours that is off just then. A web page it puts there can stay in your browser for that
  address after the agent is gone. SIA's own page is out of its reach: the sandbox keeps the ports 48630 to 48639 from
  every agent, and `sia open` takes one of them. A `--port` of your own gives that up: if you open or reload the address
  while the page is off and an agent answers there, the agent's page can get your next link and act as you. Close the
  tab of such a page when it has ended.
- **Logins in reach.** Without `sia claude-login`, agents on macOS read your login keychain when a seat uses
  Claude Code, which also holds the `gh` token, so they can push, merge and do anything else your GitHub account
  can. SIA then refuses Runs for projects, and every Run when GitHub reports its own queue public, `github.public`
  is set, or you said that a project may be public. If GitHub does not answer and you said neither, Runs go ahead.
  With a stored login, agents still hold that Claude token, because they need it to work, and on Linux it is handed
  into the sandbox. A home whose seats do not include Claude Code reads no keychain at all: nothing of yours is in
  reach there, and nothing is refused for it.
- **A sandbox that allows by default.** The macOS profile starts from "allow" and denies listed categories.
  Categories it does not list, such as hardware devices and shared memory, stay open. A bug in the operating
  system's sandbox is out of scope.
- **Text is not trusted, but it is read.** Order text, repository content, issue comments and web pages all
  reach agents. The Kernel drops GitHub authors you did not list, but an agent can still fetch a stranger's
  text over the network. Prompt injection is held only by the sandbox and the review, not prevented.
- **The checks are only as good as the check.** A project's check command can run scripts from the project's
  repository, which the implementer can edit. Put check scripts in a Line package's `tools/`, where agents
  cannot write. The reviewer is an agent too and can miss what the implementer missed.
- **Your login does the merge.** The Kernel pushes and opens pull requests with your own `gh` login, and with
  `merge_projects` true it merges them too; a home `sia init` makes leaves the merge to you. SIA sets up no branch
  protection, so with the merge on, a bug in the Kernel's own gates has no second line of defense.
- **Self-change of the Kernel (off by default).** With the Kernel Line on, a person, or a role the owner
  configured, approves every Kernel change; `kernel_line.approver` in the config says which. The approver reads
  a diff and a summary partly written by the agent under review. An approved bad Kernel runs as you, outside
  the sandbox. The guard rolls back a Kernel that does not come up, not one that comes up and misbehaves.
- **Spend can overshoot.** One agent call can run past the Run's spend cap before the Kernel stops it.
- **Linux is little proven.** The Linux sandbox's own tests pass on one real machine (Ubuntu 22.04). The whole matrix,
  `docs/linux/vm-test.sh`, has not run on any.

## Where it is enforced

The sandbox profiles are built in `kernel/launcher.py` and tested in `tests/test_isolation.py` and
`tests/test_linux_isolation.py`. The decisions behind them are in [docs/adr/README.md](docs/adr/README.md),
ADR-0006, ADR-0009 and ADR-0036. A change that adds a sandbox allowance must state its reason and risk beside it.
