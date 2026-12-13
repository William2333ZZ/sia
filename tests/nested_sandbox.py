"""起不了下一层沙箱时，把原因说在每一条没过的测试上（#755）。tests/__init__.py 导入它，导入时就接上。

在实例的沙箱里跑测试时，要起沙箱的测试全都起不来（macOS 不许沙箱里的进程再套一层，sandbox-exec 以 71 结束），
各自失败成不同的样子，看上去像被测的改动弄坏的。这里给每一条失败、出错的测试附上一句说明——只在实测确认本环境
起不了沙箱时才附。过不过一个字不改：不跳过，不把失败变成通过，也不把通过变成失败。沙箱起得了的地方什么都不附。
"""

import subprocess
import unittest

NESTED_SANDBOX_EXIT = 71
NESTED_SANDBOX_WHY = (
    f"注意：实测本环境起不了下一层沙箱（sandbox-exec 退出码 {NESTED_SANDBOX_EXIT}：跑测试的进程自己已经在沙箱里，"
    "macOS 不许再套一层）。这条测试如果要起沙箱或起实例，它在这里跑不了，这次失败不是被测的改动弄坏的，"
    "要在沙箱外重跑才算数；不起沙箱的测试，失败照旧算数。")
PROBED: list[bool] = []  # 这个进程里试过了就不再试：[起不起得了]
# 导入时就存下真的 subprocess.run：第一条失败被记下时，测试可能正把 subprocess.run 换成假的（清理还没做），
# 探测不能调到那个假的。
REAL_RUN = subprocess.run


def nested_sandbox_starts() -> bool:
    """这里起不起得了一层沙箱：真的起一个什么都放行的最小沙箱试一下。只有明确以 NESTED_SANDBOX_EXIT 结束才算起不了；
    没有 sandbox-exec（别的系统）、试的时候出了别的错，都按起得了算，失败照原样报。"""
    try:
        p = REAL_RUN(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
                     capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True
    return p.returncode != NESTED_SANDBOX_EXIT


def cannot_nest() -> bool:
    """实测本环境起不了下一层沙箱。第一次有测试没过时才试，一个进程只试一次。"""
    if not PROBED:
        PROBED.append(nested_sandbox_starts())
    return not PROBED[0]


def note(err) -> None:
    """err 是 unittest 交来的 (类型, 异常, 回溯) 或 None（没出事）。起不了沙箱时给那个异常附上说明，它跟着回溯一起显示。
    附说明用的是 add_note（Python 3.11 起才有）；更老的 Python 上没有它，就什么都不附，结果照常记。"""
    error = err[1] if err else None
    if error is None or not hasattr(error, "add_note") or not cannot_nest():
        return
    if NESTED_SANDBOX_WHY not in getattr(error, "__notes__", ()):
        error.add_note(NESTED_SANDBOX_WHY)


def _noting(plain):
    """包住 TestResult 记失败、记出错的方法：先附说明，再照常记。"""
    def add(self, test, err):
        note(err)
        plain(self, test, err)
    return add


def _noting_subtest(plain):
    """subTest 里没过的不走 addFailure / addError，unittest 在 addSubTest 里直接记，所以它也要包住。"""
    def add(self, test, subtest, err):
        note(err)
        plain(self, test, subtest, err)
    return add


unittest.TestResult.addFailure = _noting(unittest.TestResult.addFailure)
unittest.TestResult.addError = _noting(unittest.TestResult.addError)
unittest.TestResult.addSubTest = _noting_subtest(unittest.TestResult.addSubTest)
