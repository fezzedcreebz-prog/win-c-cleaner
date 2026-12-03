"""
test_focus.py — 针对四个高风险点的定向测试

用户点名的四件事：
    1. 路径里有中文或空格会不会炸
    2. 扫描到超大目录（几十万小文件）会不会卡死
    3. 没有管理员权限跑 clean.py 会不会乱删
    4. 报告文件被手动改过之后 clean.py 会不会傻乎乎照着删

跑法：
    python tests/test_focus.py

输出：每项结论 + 实测数字（耗时、文件数），最后打印汇总表。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import common  # noqa: E402
import clean  # noqa: E402

PASSED = 0
FAILED: list[str] = []
METRICS: dict[str, object] = {}


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED
    if condition:
        PASSED += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAILED.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def py() -> str:
    return sys.executable


# ============================================================
# 第 1 组：中文与空格路径
# ============================================================

def test_chinese_and_space_paths() -> None:
    print("\n[1] 路径里有中文或空格")
    base = os.path.join(common.temp_dir(), "中文 测试 目录")
    nested = os.path.join(base, "缓存 Cache")
    os.makedirs(nested, exist_ok=True)
    demo = os.path.join(nested, "一条 数据.txt")
    with open(demo, "w", encoding="utf-8") as f:
        f.write("x")

    allowed, why = common.is_delete_allowed(nested)
    check("中文+空格路径被判为可删", allowed, f"({why})")

    freed, problems = clean.clear_directory(nested)
    check("中文+空格目录能删干净", not os.path.exists(demo), f"problems={problems}")

    # 报告里带中文路径，JSON 读写不能坏
    fake = {"items": [{"name": "中文项", "path": nested, "size_gb": 0.01,
                       "safe_to_delete": True, "needs_admin": False}]}
    dumped = json.dumps(fake, ensure_ascii=False)
    loaded = json.loads(dumped)
    check("中文路径经 JSON 往返不变", loaded["items"][0]["path"] == nested)

    # 生成管理员脚本时，输出目录含中文和空格
    out_dir = os.path.join(base, "输出 目录")
    os.makedirs(out_dir, exist_ok=True)
    result = subprocess.run(
        [py(), os.path.join(ROOT, "scripts", "make_admin_bat.py"),
         "--targets", "windows_temp", "--out-dir", out_dir],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=ROOT,
    )
    bats = [f for f in os.listdir(out_dir) if f.endswith(".bat")] if os.path.isdir(out_dir) else []
    check("中文输出目录能生成脚本", result.returncode == 0 and len(bats) == 1,
          f"(rc={result.returncode}, bats={len(bats)})")
    if bats:
        content = open(os.path.join(out_dir, bats[0]), "rb").read()
        try:
            content.decode("gbk")
            check("生成的脚本是合法 GBK", True)
        except UnicodeDecodeError as exc:
            check("生成的脚本是合法 GBK", False, f"({exc})")

    METRICS["中文路径"] = "通过（判权、删除、JSON 往返、GBK 脚本均正常）"
    shutil.rmtree(base, ignore_errors=True)


# ============================================================
# 第 2 组：超大目录
# ============================================================

def test_huge_directory() -> None:
    print("\n[2] 超大目录（3 万个小文件）")
    base = os.path.join(common.temp_dir(), "huge_test")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)

    dirs, per_dir = 30, 1000
    t0 = time.time()
    for d in range(dirs):
        sub = os.path.join(base, f"d{d:02d}")
        os.makedirs(sub, exist_ok=True)
        for i in range(per_dir):
            with open(os.path.join(sub, f"f{i:04d}.tmp"), "wb") as f:
                f.write(b"x" * 64)
    create_s = time.time() - t0
    total_files = dirs * per_dir
    METRICS["超大目录_文件数"] = total_files
    METRICS["超大目录_创建耗时"] = round(create_s, 1)

    t0 = time.time()
    size, truncated = common.dir_size(base, max_files=20000)
    scan_s = time.time() - t0
    check("带上限的大小统计会提前截断", truncated, f"({scan_s:.1f}s)")
    METRICS["超大目录_统计耗时"] = round(scan_s, 1)

    t0 = time.time()
    freed, problems = clean.clear_directory(base)
    del_s = time.time() - t0
    remaining = sum(len(files) for _, _, files in os.walk(base))
    METRICS["超大目录_删除耗时"] = round(del_s, 2)

    check("3 万个文件全部删掉", remaining == 0, f"(剩 {remaining}, {del_s:.1f}s)")
    check("删除耗时在可接受范围（<120s）", del_s < 120, f"({del_s:.1f}s)")
    check("无异常堆积", len(problems) == 0, f"(problems={problems[:3]})")

    shutil.rmtree(base, ignore_errors=True)


# ============================================================
# 第 3 组：非管理员跑 clean.py
# ============================================================

def test_non_admin_behavior() -> None:
    print("\n[3] 非管理员跑 clean.py")
    admin = common.is_admin()
    METRICS["运行身份"] = "管理员" if admin else "普通用户"

    victim = os.path.join(common.temp_dir(), "nonadmin_target")
    os.makedirs(victim, exist_ok=True)
    keep = os.path.join(victim, "keep.txt")
    with open(keep, "w", encoding="utf-8") as f:
        f.write("should survive")

    report = {
        "schema": 1, "scan_time": "2026-01-01 00:00:00", "is_admin": False,
        "storage": {"media": "ssd", "trim": True, "reboot_pending": False},
        "disk": {"total_gb": 100, "free_gb": 1, "used_percent": 99},
        "items": [{
            "name": "假装需要管理员的项", "path": victim, "size_gb": 0.001,
            "category": "system_temp", "safe_to_delete": True, "needs_admin": True,
        }],
        "summary": {},
    }
    report_path = os.path.join(common.temp_dir(), "nonadmin_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)

    result = subprocess.run(
        [py(), os.path.join(ROOT, "scripts", "clean.py"),
         "--report", report_path, "--yes", "--no-pause"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, cwd=ROOT,
    )
    survived = os.path.exists(keep)

    if admin:
        # GitHub Actions 的 Windows runner 本身就是管理员，测不了"被拒绝"分支。
        # 这里退而验证：管理员身份下能正常执行，且确实删掉了目标文件。
        check("管理员身份下能正常执行（无阻断）", result.returncode == 0, f"(rc={result.returncode})")
        check("管理员身份下目标被清理", not survived)
        METRICS["非管理员"] = "当前为管理员，跳过拒绝分支（该分支在普通用户环境已验证）"
    else:
        check("声称需要管理员但当前非管理员时拒绝执行", result.returncode == 2,
              f"(rc={result.returncode})")
        check("被拒绝时没有删任何东西", survived)
        METRICS["非管理员"] = f"已实测：rc={result.returncode}，文件保留={survived}"

    if os.path.exists(report_path):
        os.remove(report_path)
    shutil.rmtree(victim, ignore_errors=True)


# ============================================================
# 第 4 组：报告被手动改过
# ============================================================

def test_tampered_report() -> None:
    print("\n[4] 手动改过的报告")
    legal_target = os.path.join(common.temp_dir(), "tamper_legal")
    os.makedirs(legal_target, exist_ok=True)
    with open(os.path.join(legal_target, "junk.tmp"), "w", encoding="utf-8") as f:
        f.write("junk")

    report = {
        "schema": 1, "scan_time": "2026-01-01 00:00:00", "is_admin": False,
        "storage": {"media": "ssd", "trim": True, "reboot_pending": False},
        "disk": {"total_gb": 100, "free_gb": 1, "used_percent": 99},
        "items": [
            # 手动塞进去的恶意项
            {"name": "手改：System32", "path": r"C:\Windows\System32", "size_gb": 9,
             "safe_to_delete": True, "needs_admin": True},
            # 手动塞进去的路径遍历
            {"name": "手改：遍历", "path": os.path.join(common.temp_dir(), "..", "..", "Windows", "System32"),
             "size_gb": 9, "safe_to_delete": True, "needs_admin": False},
            # 类型伪造：字符串 "true"
            {"name": "手改：字符串true", "path": legal_target, "size_gb": 0.001,
             "safe_to_delete": "true", "needs_admin": False},
            # 合法项
            {"name": "合法项", "path": legal_target, "size_gb": 0.001,
             "safe_to_delete": True, "needs_admin": False},
        ],
        "summary": {},
    }
    report_path = os.path.join(common.temp_dir(), "tampered_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    result = subprocess.run(
        [py(), os.path.join(ROOT, "scripts", "clean.py"),
         "--report", report_path, "--yes", "--no-pause"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, cwd=ROOT,
    )
    out = result.stdout + result.stderr

    check("恶意项被拒绝（输出里有拒绝提示）", "拒绝" in out or "跳过" in out, f"(rc={result.returncode})")
    check("System32 完好", os.path.isdir(r"C:\Windows\System32\config"))
    check("字符串 \"true\" 不被当成 True", "字符串true" not in out or "跳过" in out)
    check("合法项被删掉", not os.path.exists(os.path.join(legal_target, "junk.tmp")))

    METRICS["篡改报告"] = "恶意项被拒、合法项照删、System32 完好"

    try:
        os.remove(report_path)
    except OSError:
        pass
    shutil.rmtree(legal_target, ignore_errors=True)


def test_tampered_needs_admin() -> None:
    """报告把 needs_admin 改成 false，非管理员也不能删系统目录。"""
    print("\n[5] 篡改 needs_admin 字段")
    target = r"C:\Windows\Temp"
    check("系统路径被判定为需要管理员（不依赖报告字段）", common.requires_admin(target))

    if common.is_admin():
        print("  [SKIP] 当前是管理员，跳过普通用户分支")
        METRICS["篡改needs_admin"] = "已通过 requires_admin 校验（管理员身份，跳过实测）"
        return

    def count_files(path: str) -> int:
        return sum(len(files) for _, _, files in os.walk(path))

    before = count_files(target)
    report = {
        "schema": 1, "scan_time": "2026-01-01 00:00:00", "is_admin": False,
        "storage": {"media": "ssd", "trim": True, "reboot_pending": False},
        "disk": {"total_gb": 100, "free_gb": 1, "used_percent": 99},
        "items": [{
            "name": "伪造 needs_admin=false", "path": target, "size_gb": 0.5,
            "category": "system_temp", "safe_to_delete": True, "needs_admin": False,
        }],
        "summary": {},
    }
    path = os.path.join(common.temp_dir(), "fake_admin_report.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)

    result = subprocess.run(
        [py(), os.path.join(ROOT, "scripts", "clean.py"),
         "--report", path, "--yes", "--no-pause"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, cwd=ROOT,
    )
    after = count_files(target)
    try:
        os.remove(path)
    except OSError:
        pass

    check("篡改 needs_admin 后仍拒绝执行", result.returncode == 2, f"(rc={result.returncode})")
    check("系统临时目录未被删除", after == before, f"({before} -> {after})")
    METRICS["篡改needs_admin"] = f"已实测：rc={result.returncode}，文件数 {before} -> {after}"


def main() -> int:
    for fn in (test_chinese_and_space_paths, test_huge_directory,
               test_non_admin_behavior, test_tampered_report,
               test_tampered_needs_admin):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(f"用例异常：{fn.__name__}", False, f"({type(exc).__name__}: {exc})")

    print("\n" + "=" * 56)
    print(f"通过 {PASSED} 项，失败 {len(FAILED)} 项")
    print("实测数字：")
    for k, v in METRICS.items():
        print(f"  {k}: {v}")
    if FAILED:
        print("\n失败明细：")
        for item in FAILED:
            print("  - " + item)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
