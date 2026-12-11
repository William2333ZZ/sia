"""现有测试里，测的就是 macOS 本身、在别的系统上不用跑的（ADR-0030）。

    python3 tests/added/test_linux_skips.py     # 在 Linux 上跑名单之外的全部测试，加 tests/added/test_linux_*.py

别的没过的不许写进名单：那是毛病，要改。名单是照着测试的代码列的，哪一条其实不该在这里，以 Linux 上跑的为准。"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# "tests.模块"、"tests.模块:类" 或 "tests.模块:类.测试": 一句理由
MAC_ONLY = {
    "tests.test_isolation": "macOS 的沙箱（sandbox-exec、launchd、钥匙串、剪贴板）隔不隔得住；Linux 的在 test_linux_isolation.py",
}


def covers(entry: str, test_id: str) -> bool:
    name = entry.replace(":", ".")
    return test_id == name or test_id.startswith(name + ".")


def all_ids() -> list[str]:
    def flat(suite):
        for x in suite:
            if isinstance(x, unittest.TestSuite):
                yield from flat(x)
            else:
                yield x.id()
    return sorted(set(flat(unittest.TestLoader().discover(str(REPO), top_level_dir=str(REPO)))))


class TheList(unittest.TestCase):
    def test_every_name_exists_and_has_a_reason(self):
        ids = all_ids()
        for entry, why in MAC_ONLY.items():
            self.assertTrue(why.strip(), entry)
            self.assertTrue(any(covers(entry, i) for i in ids), f"没有这条测试：{entry}")


def main() -> int:
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    rest = [i for i in all_ids() if not any(covers(e, i) for e in MAC_ONLY)]
    codes = [subprocess.run([sys.executable, "bin/test", *rest]).returncode]
    for f in sorted((REPO / "tests" / "added").glob("test_linux_*.py")):
        print(f"\n{f.name}", flush=True)
        codes.append(subprocess.run([sys.executable, "-m", "unittest", "-v", str(f.relative_to(REPO))]).returncode)
    return 0 if not any(codes) else 1


if __name__ == "__main__":
    sys.exit(main())
