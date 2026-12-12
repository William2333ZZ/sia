import os

# Every fake Run ends each agent call with survivors.clear(), and each of its quiet passes asks the sandbox about
# every process of this user. Two quiet passes still find every leftover that stays alive; the fork-hopping cases
# in tests/test_survivors.py pin the production count.
os.environ.setdefault("SIA_TEST_QUIET_PASSES", "2")

# 起不了下一层沙箱时，每一条没过的测试都带上一句说明（#755）；导入时接上，过不过不改。
from tests import nested_sandbox  # noqa: E402,F401
