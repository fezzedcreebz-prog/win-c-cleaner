"""校验版本号在三处一致：VERSION 文件、pyproject.toml、CHANGELOG 最新一条。"""

from __future__ import annotations

import os
import re
import sys

# 同 common.py：Windows CI 控制台默认非 UTF-8，打印中文会崩
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as f:
        version = f.read().strip()

    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
        pyproject = f.read()

    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        changelog = f.read()

    problems = []

    if f'version = "{version}"' not in pyproject:
        problems.append(f"pyproject.toml 里的 version 不是 {version}")

    m = re.search(r"^## \[([0-9]+\.[0-9]+\.[0-9]+)\]", changelog, re.MULTILINE)
    if not m:
        problems.append("CHANGELOG.md 里找不到版本标题")
    elif m.group(1) != version:
        problems.append(f"CHANGELOG 最新版本是 {m.group(1)}，与 VERSION 的 {version} 不一致")

    if problems:
        for p in problems:
            print("[X] " + p)
        return 1

    print(f"[OK] 版本一致：{version}（VERSION / pyproject.toml / CHANGELOG）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
