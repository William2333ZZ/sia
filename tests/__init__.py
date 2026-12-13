import os

# Every fake Run ends each agent call with survivors.clear(), and each of its quiet passes asks the sandbox about
# every process of this user. Two quiet passes still find every leftover that stays alive; the fork-hopping cases
# in tests/test_survivors.py pin the production count.
os.environ.setdefault("SIA_TEST_QUIET_PASSES", "2")

# When the next sandbox layer cannot start, every failed test carries one line of explanation (#755). It hooks in
# on import and changes no result.
from tests import nested_sandbox  # noqa: E402,F401
