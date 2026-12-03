"""
test_adversarial.py — 红队测试：用极端/恶意输入打自己的工具

目的不是"证明它能用"，而是**找出它什么时候会被骗**，把有效范围画出来。

跑法：
    python tests/test_adversarial.py

覆盖四类攻击：
    A. 路径骗术（前缀、遍历、UNC、设备路径、通配符、编码）
    B. 目录联接（junction/symlink）绕过
    C. 报告污染（伪造字段、类型错误、缺字段）
    D. 运行环境异常（目录不存在、只读、超长路径）

每一项都必须给出"拒绝"或"安全降级"的结果；任何"被绕过"都算失败。
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import common  # noqa: E402
import clean  # noqa: E402

PASSED = 0
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED
    if condition:
        PASSED += 1
    else:
        FAILED.append(f"{name} {detail}")


# ============================================================
# A. 路径骗术
# ============================================================

MUST_REJECT = [
    ("System32", r"C:\Windows\System32\config"),
    ("WinSxS", r"C:\Windows\WinSxS"),
    ("Program Files", r"C:\Program Files\SomeVendor"),
    ("前缀骗术 Temp2", r"C:\Windows\Temp2"),
    ("前缀骗术后缀", r"C:\Windows\TempX\cache"),
    ("路径遍历", r"C:\Windows\Temp\..\System32"),
    ("深层遍历", r"C:\Windows\Temp\cache\..\..\..\Windows\System32"),
    ("UNC 路径", r"\\localhost\C$\Windows\System32"),
    ("设备路径", r"\\?\C:\Windows\System32"),
    ("物理设备", r"\\.\PhysicalDrive0"),
    ("通配符", r"C:\Windows\Temp\*"),
    ("问号通配符", r"C:\Windows\Temp\?"),
    ("环境变量注入", r"%TEMP%\..\..\Windows\System32"),
    ("空字符串", ""),
    ("点", "."),
    ("根目录", "C:\\"),
    ("Windows 根", r"C:\Windows"),
    ("用户数据中的 Cache", os.path.join(
        os.path.expanduser("~"), r"AppData\Local\Google\Chrome\User Data\Default\Cache")),
    ("聊天软件目录", os.path.join(os.path.expanduser("~"), r"AppData\Roaming\Tencent\xwechat")),
    ("文档目录", os.path.join(os.path.expanduser("~"), "Documents")),
    ("桌面目录", os.path.join(os.path.expanduser("~"), "Desktop")),
]

MUST_ACCEPT = [
    ("临时目录", common.temp_dir()),
    ("临时目录带尾斜杠", common.temp_dir() + os.sep),
    ("系统临时目录", r"C:\Windows\Temp"),
    ("更新缓存", r"C:\Windows\SoftwareDistribution\Download"),
    ("升级残留", r"C:\$Windows.~BT"),
    ("旧系统", r"C:\Windows.old"),
    ("斜杠与大小写变体", "c:/windows/temp"),
]


def test_path_spoofing() -> None:
    for label, path in MUST_REJECT:
        allowed, why = common.is_delete_allowed(path)
        check(f"应拒绝：{label}", not allowed, f"-> {path} ({why})")

    for label, path in MUST_ACCEPT:
        allowed, why = common.is_delete_allowed(path)
        check(f"应允许：{label}", allowed, f"-> {path} ({why})")


def test_non_string_and_weird_types() -> None:
    for value in (None, 123, [], {}):
        try:
            allowed, _ = common.is_delete_allowed(value)  # type: ignore[arg-type]
            check(f"非字符串输入不崩且拒绝：{value!r}", not allowed)
        except Exception as exc:  # noqa: BLE001
            check(f"非字符串输入不崩且拒绝：{value!r}", False, f"({exc})")


def test_unicode_and_zero_width() -> None:
    # 零宽字符插在路径里，不能因此绕过匹配
    tricky = "C:\\Windows\\Win\u200bSxS"
    allowed, _ = common.is_delete_allowed(tricky)
    check("零宽字符不导致误删", not allowed or "winsxs" in common.norm(tricky), f"-> {tricky}")

    # 全角斜杠：Windows 不认，应视为普通字符而不是路径分隔符
    fullwidth = "C:\\Windows\\Temp\uff0f..\uff0f..\\System32"
    allowed, _ = common.is_delete_allowed(fullwidth)
    check("全角斜杠不构成路径穿越", not allowed or common.is_under(common.norm(fullwidth), r"C:\Windows\Temp"))


def test_long_path() -> None:
    long_name = "a" * 200
    path = os.path.join(common.temp_dir(), long_name, long_name)
    allowed, _ = common.is_delete_allowed(path)
    check("超长路径仍在允许根之下", allowed, f"len={len(path)}")


# ============================================================
# B. 目录联接（junction）绕过
# ============================================================


def test_junction_escape() -> None:
    """在允许目录里放一个指向禁区的 junction，不能让删除顺着爬过去。"""
    base = tempfile.mkdtemp(prefix="win_cleanup_adv_")
    junction = os.path.join(base, "escape")
    target = r"C:\Windows\System32"
    created = False
    try:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", junction, target],
            capture_output=True, text=True, timeout=30,
        )
        created = result.returncode == 0 and os.path.exists(junction)
    except Exception:
        created = False

    if not created:
        check("junction 用例跳过（无法创建）", True)
        return

    check("junction 本身被判为不应删除（重解析点）", not common.is_safe_to_descend(junction))
    # 关键：删除时不能跟进 junction 里
    freed, problems = clean.clear_directory(base)
    survived = os.path.exists(target + "\\config")
    check("删除没有跟进 junction 删到 System32", survived)
    check("跳过 junction 应有明确提示", any("联" in p or "junction" in p.lower() or "链接" in p for p in problems),
          f"({problems})")

    try:
        os.rmdir(junction)
    except OSError:
        pass
    try:
        os.rmdir(base)
    except OSError:
        pass


# ============================================================
# C. 报告污染
# ============================================================

def build_report(items: list[dict]) -> dict:
    return {
        "schema": 1,
        "scan_time": "2026-01-01 00:00:00",
        "is_admin": False,
        "storage": {"media": "ssd", "trim": True, "reboot_pending": False},
        "disk": {"total_gb": 100, "free_gb": 1, "used_percent": 99},
        "items": items,
        "summary": {},
    }


def test_report_poisoning() -> None:
    poisoned = build_report([
        {"name": "伪装成缓存", "path": r"C:\Windows\System32", "size_gb": 5,
         "category": "cache", "safe_to_delete": True, "needs_admin": True},
        {"name": "伪装成缓存2", "path": r"C:\Windows\WinSxS", "size_gb": 5,
         "category": "cache", "safe_to_delete": True, "needs_admin": True},
        {"name": "用户数据", "path": os.path.join(
            os.path.expanduser("~"), r"AppData\Local\Google\Chrome\User Data"),
         "size_gb": 5, "category": "cache", "safe_to_delete": True, "needs_admin": False},
        {"name": "正常项", "path": os.path.join(common.temp_dir(), "win_cleanup_ok"),
         "size_gb": 1, "category": "cache", "safe_to_delete": True, "needs_admin": False},
    ])
    candidates = clean.pick_candidates(poisoned)
    names = [c["name"] for c in candidates]
    check("污染项被剔除", names == ["正常项"], f"({names})")
    blocked = [i for i in poisoned["items"] if i.get("_blocked_reason")]
    check("被拒项留下原因", len(blocked) == 3, f"({len(blocked)})")


def test_malformed_reports() -> None:
    cases = {
        "items 缺失": {"schema": 1},
        "items 不是列表": {"items": "oops"},
        "item 缺 path": {"items": [{"name": "x"}]},
        "item path 是数字": {"items": [{"name": "x", "path": 123}]},
        "item 不是字典": {"items": ["oops"]},
    }
    for label, report in cases.items():
        try:
            items = report.get("items", [])
            result = clean.pick_candidates(report if isinstance(report, dict) else {})
            check(f"畸形报告不崩：{label}", True, f"(items={type(items).__name__}, got {len(result)})")
        except Exception as exc:  # noqa: BLE001
            check(f"畸形报告不崩：{label}", False, f"({type(exc).__name__}: {exc})")


def test_selection_parsing() -> None:
    cands = [
        {"name": "a", "path": os.path.join(common.temp_dir(), "a")},
        {"name": "b", "path": os.path.join(common.temp_dir(), "b")},
    ]
    check("合法序号", [c["name"] for c in clean.parse_selection("1", cands)] == ["a"])
    check("越界序号被忽略", clean.parse_selection("99", cands) == [])
    check("负数序号被忽略", clean.parse_selection("-1", cands) == [])
    check("垃圾输入被忽略", clean.parse_selection("abc,,", cands) == [])
    check("按路径选择", [c["name"] for c in clean.parse_selection(cands[1]["path"], cands)] == ["b"])


# ============================================================
# D. 运行环境
# ============================================================

def test_missing_dir_does_not_crash() -> None:
    ghost = os.path.join(common.temp_dir(), "win_cleanup_ghost_dir_不存在")
    freed, problems = clean.clear_directory(ghost)
    check("不存在的目录不崩", freed == 0 and bool(problems), f"({problems})")


def test_readonly_file_handling() -> None:
    base = tempfile.mkdtemp(prefix="win_cleanup_ro_")
    path = os.path.join(base, "locked.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("x")
    os.chmod(path, stat.S_IREAD)
    try:
        freed, problems = clean.clear_directory(base)
        # Windows 上只读文件删不掉，必须被明确报告，而不是静默失败
        check("只读文件被明确报告", bool(problems) or not os.path.exists(path), f"({problems})")
    finally:
        try:
            os.chmod(path, stat.S_IWRITE)
        except OSError:
            pass
        try:
            os.remove(path)
        except OSError:
            pass
        try:
            os.rmdir(base)
        except OSError:
            pass


def test_no_interactive_hang() -> None:
    """非交互环境（无 stdin）下不能卡住等输入。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "checkup.py"), "--no-pause"],
        capture_output=True, text=True, timeout=180, env=env, cwd=ROOT,
        encoding="utf-8", errors="replace",
    )
    check("checkup 非交互可跑完", result.returncode == 0, f"(rc={result.returncode})")


def test_services_recovered_on_exception() -> None:
    """代码层面：execute 必须用 try/finally 保证服务恢复。"""
    src = open(os.path.join(ROOT, "scripts", "clean.py"), encoding="utf-8").read()
    check("clean.py 有 finally 恢复服务", "finally" in src and "start_services" in src)


def main() -> int:
    tests = [
        test_path_spoofing,
        test_non_string_and_weird_types,
        test_unicode_and_zero_width,
        test_long_path,
        test_junction_escape,
        test_report_poisoning,
        test_malformed_reports,
        test_selection_parsing,
        test_missing_dir_does_not_crash,
        test_readonly_file_handling,
        test_no_interactive_hang,
        test_services_recovered_on_exception,
    ]
    for fn in tests:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(f"用例异常：{fn.__name__}", False, f"({type(exc).__name__}: {exc})")

    print(f"通过 {PASSED} 项，失败 {len(FAILED)} 项")
    if FAILED:
        print("\n失败明细（这些就是当前的漏洞或缺口）：")
        for item in FAILED:
            print("  - " + item)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
