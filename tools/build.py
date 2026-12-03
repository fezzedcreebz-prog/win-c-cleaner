"""
build.py — 打发布包

产出（都在 dist/ 下）：
    win-cleanup-<版本>.zip
    win-cleanup-<版本>.tar.gz
    SHA256SUMS.txt

用法：
    python tools/build.py            # 打包
    python tools/build.py --check    # 只校验已有产物（CI 用）

为什么不用 pip 打包：这是一套**脚本包**，靠目录相对路径运行（scripts/*.py 里会
`sys.path.insert` 找同目录的 common.py）。改成可 pip 安装的包要重排目录结构，
价值不大，反而容易把"用户直接右键运行"的用法搞坏。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tarfile
import zipfile

# 同 common.py：Windows CI 控制台默认非 UTF-8，打印中文会崩
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
PREFIX = "win-cleanup"

TOP_FILES = [
    "SKILL.md",
    "README.md",
    "SAFETY-RULES.md",
    "ENGINEERING.md",
    "GUIDE-FOR-AI.md",
    "CHANGELOG.md",
    "LICENSE",
    "VERSION",
    "pyproject.toml",
    ".gitignore",
    ".gitattributes",
]

DIRS = ["docs", "examples", "scripts", "tests", "tools", ".github"]

# 生成的、不该进发布包的东西
EXCLUDE_NAMES = {"preview.html", "__pycache__", "reports", "dist", ".git"}
EXCLUDE_SUFFIXES = {".pyc", ".log", ".lock"}


def read_version() -> str:
    path = os.path.join(ROOT, "VERSION")
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def collect() -> list[str]:
    """返回相对于仓库根目录的文件列表。"""
    files: list[str] = []
    for name in TOP_FILES:
        path = os.path.join(ROOT, name)
        if os.path.isfile(path):
            files.append(name)

    for d in DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in EXCLUDE_NAMES]
            for fn in filenames:
                if fn in EXCLUDE_NAMES:
                    continue
                if os.path.splitext(fn)[1].lower() in EXCLUDE_SUFFIXES:
                    continue
                full = os.path.join(dirpath, fn)
                files.append(os.path.relpath(full, ROOT).replace("\\", "/"))
    return sorted(set(files))


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build() -> int:
    version = read_version()
    files = collect()
    if not files:
        print("[X] 没收集到任何文件")
        return 1

    os.makedirs(DIST, exist_ok=True)
    zip_path = os.path.join(DIST, f"{PREFIX}-{version}.zip")
    tar_path = os.path.join(DIST, f"{PREFIX}-{version}.tar.gz")

    for old in (zip_path, tar_path):
        if os.path.exists(old):
            os.remove(old)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            zf.write(os.path.join(ROOT, rel), f"{PREFIX}/{rel}")

    with tarfile.open(tar_path, "w:gz") as tf:
        for rel in files:
            tf.add(os.path.join(ROOT, rel), arcname=f"{PREFIX}/{rel}")

    sums = []
    for path in (zip_path, tar_path):
        sums.append(f"{sha256(path)}  {os.path.basename(path)}")
    sums_path = os.path.join(DIST, "SHA256SUMS.txt")
    with open(sums_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(sums) + "\n")

    print(f"[OK] 版本 {version}")
    print(f"[OK] 收集 {len(files)} 个文件")
    for path in (zip_path, tar_path):
        print(f"     {os.path.basename(path):32} {os.path.getsize(path) / 1024:.1f} KB")
    print(f"     SHA256SUMS.txt")
    return 0


def check() -> int:
    version = read_version()
    zip_path = os.path.join(DIST, f"{PREFIX}-{version}.zip")
    tar_path = os.path.join(DIST, f"{PREFIX}-{version}.tar.gz")
    sums_path = os.path.join(DIST, "SHA256SUMS.txt")

    problems: list[str] = []
    for path in (zip_path, tar_path, sums_path):
        if not os.path.exists(path):
            problems.append(f"缺少产物：{os.path.basename(path)}")

    if problems:
        for p in problems:
            print("[X] " + p)
        return 1

    expected = set(collect())

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if len(names) != len(expected):
            problems.append(f"zip 文件数 {len(names)} 与预期 {len(expected)} 不符")
        for name in names:
            if not name.startswith(PREFIX + "/"):
                problems.append(f"zip 内路径缺少前缀：{name}")
            rel = name[len(PREFIX) + 1:]
            if rel and rel not in expected:
                problems.append(f"zip 内有非预期文件：{rel}")
            if "__pycache__" in name or name.endswith(".pyc"):
                problems.append(f"zip 内混入了缓存：{name}")

    with tarfile.open(tar_path) as tf:
        tar_names = tf.getnames()
        if len(tar_names) != len(expected):
            problems.append(f"tar 文件数 {len(tar_names)} 与预期 {len(expected)} 不符")

    # 校验 SHA256SUMS 与实际一致
    with open(sums_path, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    recorded = {}
    for line in lines:
        digest, name = line.split(maxsplit=1)
        recorded[name.strip()] = digest
    for name, digest in recorded.items():
        path = os.path.join(DIST, name)
        if not os.path.exists(path):
            problems.append(f"SHA256SUMS 里引用了不存在的文件：{name}")
        elif sha256(path) != digest:
            problems.append(f"校验和不匹配：{name}")

    if problems:
        for p in problems:
            print("[X] " + p)
        return 1

    print(f"[OK] 校验通过：{len(expected)} 个文件，2 个产物，校验和一致")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="打发布包 / 校验产物")
    parser.add_argument("--check", action="store_true", help="只校验 dist/ 里的产物")
    args = parser.parse_args()
    return check() if args.check else build()


if __name__ == "__main__":
    sys.exit(main())
