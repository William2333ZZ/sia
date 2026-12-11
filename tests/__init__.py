import os

# Every fake Run ends each agent call with survivors.clear(), and each of its quiet passes asks the sandbox about
# every process of this user. Two quiet passes still find every leftover that stays alive; the fork-hopping cases
# in tests/test_survivors.py pin the production count.
os.environ.setdefault("SIA_TEST_QUIET_PASSES", "2")
