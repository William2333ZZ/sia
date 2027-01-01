import os

# Every fake Run ends each agent call with survivors.clear(), and each of its quiet passes asks the sandbox about
# every process of this user. Two quiet passes still find every leftover that stays alive; the fork-hopping cases
# in tests/test_survivors.py pin the production count.
os.environ.setdefault("SIA_TEST_QUIET_PASSES", "2")

# Nothing that a test starts acts as the person who runs the tests. A command that names no home finds none, neither ~/sia-home
# nor the shell's SIA_HOME (tests/test_which_home.py gives it a HOME of its own). gh finds no login, and a git that a test starts
# reaches only folders on this computer. The git of a project takes no GIT_ variable (project_tree._env), so there a test gives
# git_remote a folder. A stand-in for gh on the PATH is not enough, because SIA looks for gh in fixed places.
AS_NOBODY = {"SIA_HOME": "", "GH_CONFIG_DIR": os.devnull, "GIT_ALLOW_PROTOCOL": "file"}
if not (os.environ.get("SIA_LIVE") or os.environ.get("SIA_LIVE_GITHUB")):
    os.environ.update(AS_NOBODY)
    for token in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        os.environ.pop(token, None)

# When the next sandbox layer cannot start, every failed test carries one line of explanation (#755). It hooks in
# on import and changes no result.
from tests import nested_sandbox  # noqa: E402,F401
