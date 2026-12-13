"""Claude Code's own long-lived login (protected Kernel; locked Order #22; extends ADR-0006).

The user runs `sia claude-login` once in a terminal:
- The Kernel runs `claude setup-token` for the user in a pseudo-terminal. The login address, prompts and paste code
  show to the user as usual.
- As soon as the "token created" part appears, the Kernel stops forwarding to the screen. It takes the token from
  that output and stores it straight in the Kernel store (<home>/kernel/credentials/claude-oauth-token; only the
  owner can read the folder and the file).
- The token is never shown, and never goes into command arguments, shell history, the clipboard or any chat window.

From then on every Claude Code instance logs in with this token: the Kernel opens a pipe, writes the token into it and
hands the instance only the read end (CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR). The token is not in the instance's
environment, and the commands the instance runs cannot reach the pipe (child processes of Claude Code inherit only
standard input and output). Instances no longer need to read the keychain (launcher.Instance.keychain).
"""

from __future__ import annotations

import os
import re
import select
import sys

from kernel import supply

TOKEN_RE = re.compile(rb"sk-ant-oat[0-9A-Za-z_\-]{20,}")
ANSI_RE = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Za-z0-9]")
# Once any of these appears, stop forwarding to the screen (the token follows right after).
STOP_AT = (b"Long-lived authentication token created", b"Your OAuth token", b"sk-ant-")
SAVED_NOTE = "(The token was not shown: the Kernel stored it straight in the Kernel store, where only you can read it.)"
# Linux is often a machine without a screen (a server, reached over SSH): the sign-in then happens on another device.
HEADLESS_HINT = (b"No browser here? Open the address below on any device, sign in there, and paste the code it shows "
                 b"back into this terminal.\r\n")


def token_file(kernel_dir) -> "os.PathLike":
    from pathlib import Path
    return Path(kernel_dir) / "credentials" / "claude-oauth-token"


def has_token(kernel_dir) -> bool:
    return token_file(kernel_dir).is_file()


def read_token(kernel_dir) -> bytes:
    """For the Kernel handing the token to an instance (read and written straight into the pipe; never printed or logged)."""
    return token_file(kernel_dir).read_bytes().strip()


def save_token(kernel_dir, token: bytes) -> None:
    f = token_file(kernel_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(f.parent, 0o700)
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, token + b"\n")
    finally:
        os.close(fd)
    os.replace(tmp, f)


def _held_suffix(buf: bytes) -> int:
    """How many bytes at the end of buf may start one of the STOP_AT phrases (hold them back unforwarded and decide
    when the next chunk comes)."""
    best = 0
    for phrase in STOP_AT:
        for n in range(min(len(phrase) - 1, len(buf)), 0, -1):
            if buf.endswith(phrase[:n]):
                best = max(best, n)
                break
    return best


class Filter:
    """Forward setup-token's output to the user up to the "token created" part; keep what follows without forwarding it."""

    def __init__(self, out) -> None:
        self.out, self.pending, self.captured, self.stopped = out, b"", b"", False

    def feed(self, data: bytes) -> None:
        if self.stopped:
            self.captured += data
            return
        buf = self.pending + data
        cut = min((i for i in (buf.find(p) for p in STOP_AT) if i >= 0), default=-1)
        if cut >= 0:
            self._emit(buf[:cut])
            self.captured += buf[cut:]
            self.stopped = True
            self.pending = b""
            return
        hold = _held_suffix(buf)
        self._emit(buf[:len(buf) - hold])
        self.pending = buf[len(buf) - hold:]

    def _emit(self, data: bytes) -> None:
        if data:
            self.out.write(TOKEN_RE.sub(b"[...]", data))
            self.out.flush()

    def token(self) -> bytes | None:
        plain = ANSI_RE.sub(b"", self.captured + self.pending)  # the terminal is wide enough that the token never wraps: a newline is its end
        m = TOKEN_RE.search(plain)
        return m.group(0) if m else None


def run(kernel_dir, binary, env: dict | None = None, out=None, stdin_fd: int | None = None,
        system: str = sys.platform) -> tuple[int, str]:
    """Run `<binary> setup-token` in a pseudo-terminal and store the token in the Kernel store. Returns (exit status, plain text).
    binary: the file, or what launcher.find found (a missing program is "not installed", and nothing runs).
    On Linux it first says how to sign in from another device (HEADLESS_HINT)."""
    if not isinstance(binary, str):
        if not binary.path:
            how = supply.program(binary.name).install
            return 2, (f"{binary.missing()}. Install it ({how}), or name its file in the Kernel config: "
                       f'"tools": {{"{binary.name}": "/absolute/path"}}. `sia doctor` checks this machine.')
        binary = binary.real
    import fcntl
    import pty
    import struct
    import termios
    import tty
    out = out or sys.stdout.buffer
    stdin_fd = sys.stdin.fileno() if stdin_fd is None else stdin_fd
    if system == "linux":
        out.write(HEADLESS_HINT)
        out.flush()
    pid, master = pty.fork()
    if pid == 0:  # child process: run setup-token in the pseudo-terminal
        try:
            os.execve(binary, [binary, "setup-token"], env if env is not None else dict(os.environ))
        finally:
            os._exit(127)
    # a wider terminal: the token does not wrap.
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 400, 0, 0))
    raw = os.isatty(stdin_fd)
    saved = termios.tcgetattr(stdin_fd) if raw else None
    if raw:
        tty.setraw(stdin_fd)
    filt = Filter(out)
    try:
        fds = [master, stdin_fd]
        while True:
            try:
                ready, _, _ = select.select(fds, [], [], 0.5)
            except InterruptedError:
                continue
            if master in ready:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    data = b""
                if not data:
                    break
                filt.feed(data)
            if stdin_fd in ready:
                data = os.read(stdin_fd, 1024)
                if data:
                    os.write(master, data)
                else:
                    fds = [master]
    finally:
        if raw:
            termios.tcsetattr(stdin_fd, termios.TCSAFLUSH, saved)
        os.close(master)
    _, status = os.waitpid(pid, 0)
    token = filt.token()
    if not token:
        return 3, ("\nNo token received: claude setup-token did not finish (or its output format changed). Nothing was "
                   "written to the Kernel store. You can run `sia claude-login` again.")
    save_token(kernel_dir, token)
    return 0, (f"\n{SAVED_NOTE}\nClaude Code's own long-lived login is saved. SIA's Claude instances log in with it from "
               "now on and no longer read the keychain. Your own Claude Code login in your terminal is not affected.")
