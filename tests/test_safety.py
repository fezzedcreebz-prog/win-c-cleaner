"""
test_safety.py — 安全规则的回归测试

直接跑，不需要 pytest：
    python tests/test_safety.py

改任何安全逻辑（common.py）都必须先让这里全绿（ENGINEERING.md 第四节）。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import common  # noqa: E402
import make_admin_bat  # noqa: E402

PASSED = 0
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED
    if condition:
        PASSED += 1
    else:
        FAILED.append(f"{name} {detail}")


def test_user_data_is_protected() -> None:
    home = os.path.expanduser("~")
    cases = [
        os.path.join(home, r"AppData\Local\Google\Chrome\User Data\Default"),
        os.path.join(home, r"AppData\Local\Huawei\HuaweiBrowser\User Data"),
        os.path.join(home, r"AppData\Roaming\Tencent\xwechat"),
        os.path.join(home, r"AppData\Local\DingTalk_91"),
        os.path.join(home, r"AppData\Roaming\Feishu"),
    ]
    for path in cases:
        protected, _ = common.is_protected(path)
        check("用户数据应判为禁区", protected, f"-> {path}")


def test_system_paths_rejected() -> None:
    cases = [
        r"C:\Windows\System32",
        r"C:\Windows\WinSxS",
        r"C:\Program Files\SomeApp",
        r"C:\Program Files (x86)\SomeApp",
        os.path.join(os.path.expanduser("~"), "Documents"),
        os.path.join(os.path.expanduser("~"), "Desktop"),
    ]
    for path in cases:
        allowed, why = common.is_delete_allowed(path)
        check("系统/个人路径应被拒绝", not allowed, f"-> {path} ({why})")


def test_prefix_trap() -> None:
    # C:\Windows\Temp2 不能被当成 C:\Windows\Temp 的子目录
    check(
        "前缀陷阱：Temp2 不算 Temp 的子路径",
        not common.is_under(r"C:\Windows\Temp2", r"C:\Windows\Temp"),
    )
    check(
        "真正的子路径要能识别",
        common.is_under(r"C:\Windows\Temp\abc", r"C:\Windows\Temp"),
    )
    allowed, _ = common.is_delete_allowed(r"C:\Windows\Temp2")
    check("白名单外路径被拒绝", not allowed, "-> C:\\Windows\\Temp2")


def test_allowed_targets() -> None:
    cases = [
        common.temp_dir(),
        r"C:\Windows\Temp",
        r"C:\Windows\SoftwareDistribution\Download",
        r"C:\$Windows.~BT",
        r"C:\Windows.old",
        r"C:\$WinREAgent",
    ]
    for path in cases:
        allowed, why = common.is_delete_allowed(path)
        check("允许清理的目标应通过", allowed, f"-> {path} ({why})")


def test_cache_name_whitelist() -> None:
    check("Cache 是缓存", common.is_cache_dirname("Cache"))
    check("大小写无关", common.is_cache_dirname("cache"))
    check("Code Cache 是缓存", common.is_cache_dirname("Code Cache"))
    check("User Data 不是缓存", not common.is_cache_dirname("User Data"))
    check("CacheStorage 不是缓存", not common.is_cache_dirname("CacheStorage"))
    check("随便一个名字不是缓存", not common.is_cache_dirname("Storage"))


def test_wildcard_rejected() -> None:
    path = os.path.join(common.temp_dir(), "*")
    allowed, why = common.is_delete_allowed(path)
    check("含通配符的路径被拒绝", not allowed, f"({why})")


def test_scan_targets_all_whitelisted() -> None:
    """scan.py 会报告的每个固定目标，都必须能通过白名单校验。"""
    import scan  # noqa: WPS433

    for target in scan.known_targets():
        allowed, why = common.is_delete_allowed(target["path"])
        check("扫描目标必须过白名单", allowed, f"-> {target['path']} ({why})")


def test_admin_bat_is_gbk() -> None:
    bat = make_admin_bat.build_bat(["update_cache"])
    check("bat 含中文", any(ord(ch) > 127 for ch in bat))
    try:
        encoded = bat.encode("gbk")
        decoded = encoded.decode("gbk")
        check("bat 可按 GBK 编码/解码", decoded == bat)
    except UnicodeEncodeError as exc:
        check("bat 可按 GBK 编码/解码", False, f"({exc})")
    check("bat 不含 UTF-8 BOM", not bat.startswith("\ufeff"))


def main() -> int:
    tests = [
        test_user_data_is_protected,
        test_system_paths_rejected,
        test_prefix_trap,
        test_allowed_targets,
        test_cache_name_whitelist,
        test_wildcard_rejected,
        test_scan_targets_all_whitelisted,
        test_admin_bat_is_gbk,
    ]
    for fn in tests:
        fn()

    print(f"通过 {PASSED} 项，失败 {len(FAILED)} 项")
    if FAILED:
        print("\n失败明细：")
        for item in FAILED:
            print("  - " + item)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
