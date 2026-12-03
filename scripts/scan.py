"""
scan.py — C 盘体检，只读不删

用法：
    python scripts/scan.py              # 完整扫描
    python scripts/scan.py --fast       # 只看已知目标（快，不遍历 AppData）
    python scripts/scan.py --no-pause   # 非交互环境

产出：
    reports/scan_<时间>.json   给程序读
    reports/scan_<时间>.md     给人读

守则：本脚本不得删除任何东西（ENGINEERING.md R1）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

MAX_DEPTH = 4
MIN_CACHE_MB = 50
MIN_LEFTOVER_MB = 200

# 路径 -> make_admin_bat.py 里的目标名（用于报告里给出下一步命令）
ADMIN_TARGET_KEYS = {
    r"C:\Windows\SoftwareDistribution\Download": "update_cache",
    r"C:\Windows\Temp": "windows_temp",
    r"C:\$Windows.~BT": "upgrade_leftover",
    r"C:\Windows.old": "old_windows",
}


def known_targets() -> list[dict]:
    """固定的系统级清理目标。"""
    return [
        {
            "name": "Windows 更新缓存",
            "path": r"C:\Windows\SoftwareDistribution\Download",
            "category": "system_temp",
            "needs_admin": True,
            "impact": "已安装的更新不受影响，下次更新会重新下载",
        },
        {
            "name": "系统临时文件",
            "path": r"C:\Windows\Temp",
            "category": "system_temp",
            "needs_admin": True,
            "impact": "系统产生的临时文件，被占用的会跳过",
        },
        {
            "name": "你的临时文件",
            "path": common.temp_dir(),
            "category": "cache",
            "needs_admin": False,
            "impact": "你账户下的临时文件，正在运行的程序占用的会跳过",
        },
        {
            "name": "系统升级残留包",
            "path": r"C:\$Windows.~BT",
            "category": "system_temp",
            "needs_admin": True,
            "impact": "上次大版本升级的安装包，删掉等于放弃这次待装升级",
        },
        {
            "name": "旧系统备份",
            "path": r"C:\Windows.old",
            "category": "system_temp",
            "needs_admin": True,
            "impact": "升级前的旧系统，删掉就无法回退到旧版本",
        },
        {
            "name": "WinRE 升级缓存",
            "path": r"C:\$WinREAgent",
            "category": "system_temp",
            "needs_admin": True,
            "impact": "恢复环境升级的中间产物，正式版发布后可删",
        },
    ]


def scan_known_targets(is_admin: bool) -> list[dict]:
    results = []
    for t in known_targets():
        path = t["path"]
        if not os.path.exists(path):
            continue

        if t["needs_admin"] and not is_admin:
            # 没有管理员权限也尽力测一下：很多目录其实能读到一部分（比如 Windows.old），
            # 只报"需管理员查看"会让用户误以为这里没什么东西。
            size, _ = common.dir_size(path, max_files=50000)
            if size > 10 * 1024 * 1024:
                results.append({
                    "name": t["name"],
                    "path": path,
                    "size_gb": common.bytes_to_gb(size),
                    "size_estimated": True,
                    "category": t["category"],
                    "safe_to_delete": "uncertain",
                    "needs_admin": True,
                    "reason": "需要管理员权限才能删除；上面的体积是普通权限能读到的部分，实际可能更大",
                    "impact": t["impact"],
                })
            else:
                results.append({
                    "name": t["name"],
                    "path": path,
                    "size_gb": None,
                    "category": t["category"],
                    "safe_to_delete": "uncertain",
                    "needs_admin": True,
                    "reason": "需要管理员权限才能查看大小和删除",
                    "impact": t["impact"],
                })
            continue

        size, estimated = common.dir_size(path)
        if size < 10 * 1024 * 1024:
            continue

        allowed, why = common.is_delete_allowed(path)
        results.append({
            "name": t["name"],
            "path": path,
            "size_gb": common.bytes_to_gb(size),
            "size_estimated": estimated,
            "category": t["category"],
            "safe_to_delete": True if allowed else "uncertain",
            "needs_admin": t["needs_admin"],
            "reason": why,
            "impact": t["impact"],
        })
    return results


def scan_appdata_caches() -> list[dict]:
    """只在 AppData 下找名字命中白名单的缓存目录。"""
    results: list[dict] = []
    roots = [
        os.path.join(os.path.expanduser("~"), "AppData", "Local"),
        os.path.join(os.path.expanduser("~"), "AppData", "Roaming"),
    ]
    for root in roots:
        if os.path.isdir(root):
            walk_caches(root, results, depth=0)
    return results


def walk_caches(root: str, results: list[dict], depth: int) -> None:
    if depth > MAX_DEPTH:
        return
    try:
        entries = list(os.scandir(root))
    except OSError:
        return

    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue

        if common.is_protected(entry.path)[0]:
            continue

        if common.is_cache_dirname(entry.name):
            size, _ = common.dir_size(entry.path, max_files=20000)
            if size < MIN_CACHE_MB * 1024 * 1024:
                continue
            allowed, why = common.is_delete_allowed(entry.path)
            results.append({
                "name": f"缓存：{os.path.basename(root)}\\{entry.name}",
                "path": entry.path,
                "size_gb": common.bytes_to_gb(size),
                "category": "cache",
                "safe_to_delete": True if allowed else "uncertain",
                "needs_admin": False,
                "reason": why,
                "impact": "软件会自动重建，只影响下一次启动速度",
            })
            continue

        walk_caches(entry.path, results, depth + 1)


def scan_leftovers() -> list[dict]:
    """AppData\\Local 下体积大、又不属于任何已安装程序的目录。

    这类一律标 uncertain —— 可能是残留，也可能是某个绿色软件/便携版的数据。
    """
    results: list[dict] = []
    local = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    if not os.path.isdir(local):
        return results

    program_names = set()
    for pf in (r"C:\Program Files", r"C:\Program Files (x86)"):
        if os.path.isdir(pf):
            try:
                program_names.update(e.name.lower() for e in os.scandir(pf) if e.is_dir())
            except OSError:
                pass

    try:
        entries = list(os.scandir(local))
    except OSError:
        return results

    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if common.is_protected(entry.path)[0]:
            continue
        if entry.name.lower() in program_names:
            continue

        size, _ = common.dir_size(entry.path, max_files=20000)
        if size < MIN_LEFTOVER_MB * 1024 * 1024:
            continue

        results.append({
            "name": f"可能是残留：{entry.name}",
            "path": entry.path,
            "size_gb": common.bytes_to_gb(size),
            "category": "leftover",
            "safe_to_delete": "uncertain",
            "needs_admin": False,
            "reason": "程序目录里找不到同名软件，但它也可能是便携版/绿色软件的数据，需要你确认",
            "impact": "确认软件已经卸载才可删；否则会丢配置",
        })
    return results


def build_report(is_admin: bool, fast: bool) -> dict:
    items = scan_known_targets(is_admin)
    if not fast:
        items += scan_appdata_caches()
        items += scan_leftovers()

    safe_items = [i for i in items if i["safe_to_delete"] is True]
    uncertain_items = [i for i in items if i["safe_to_delete"] == "uncertain"]
    total = common.total_bytes()
    free = common.free_bytes()

    return {
        "schema": 1,
        "tool": "win-cleanup",
        "scan_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "drive": "C:",
        "is_admin": is_admin,
        "storage": {
            "media": common.media_type(),
            "trim": common.trim_enabled(),
            "reboot_pending": common.reboot_pending(),
        },
        "disk": {
            "total_gb": common.bytes_to_gb(total),
            "free_gb": common.bytes_to_gb(free),
            "used_percent": round((1 - free / max(total, 1)) * 100, 1),
        },
        "items": items,
        "notes": [
            "浏览器缓存（Chrome/Edge/国产浏览器）默认不清理：它们位于 User Data 目录内，"
            "而该目录同时存放收藏夹与密码，按 R4 一律不碰。需要清浏览器缓存请在浏览器设置里清。",
            "C:\\$Windows.~BT 删除后，如果系统仍在推送该升级，Windows 会重新下载（可能几天后再次出现）。",
        ],
        "summary": {
            "safe_count": len(safe_items),
            "uncertain_count": len(uncertain_items),
            "safe_total_gb": round(sum(i["size_gb"] or 0 for i in safe_items), 2),
            "uncertain_total_gb": round(sum(i["size_gb"] or 0 for i in uncertain_items), 2),
        },
    }


def render_markdown(report: dict) -> str:
    d = report["disk"]
    s = report["summary"]
    lines = [
        f"# C 盘扫描报告（{report['scan_time']}）",
        "",
        f"- 总容量：{d['total_gb']} GB",
        f"- 可用空间：**{d['free_gb']} GB**（已用 {d['used_percent']}%）",
        f"- 管理员权限：{'是' if report['is_admin'] else '否'}",
        f"- 系统盘：{report['storage']['media']}，TRIM：{report['storage']['trim']}",
        "",
        f"**可安全清理 {s['safe_count']} 项，约 {s['safe_total_gb']} GB；"
        f"需确认 {s['uncertain_count']} 项，约 {s['uncertain_total_gb']} GB。**",
        "",
        "## 可以安全删除",
        "",
        "| 项目 | 大小 | 删了会怎样 |",
        "|---|---|---|",
    ]
    for i in report["items"]:
        if i["safe_to_delete"] is not True:
            continue
        size = f"{i['size_gb']} GB" if i["size_gb"] is not None else "需管理员查看"
        lines.append(f"| {i['name']} | {size} | {i.get('impact', '')} |")

    uncertain = [i for i in report["items"] if i["safe_to_delete"] == "uncertain"]
    if uncertain:
        lines += ["", "## 需要你确认", "", "| 项目 | 大小 | 为什么不能自动删 |", "|---|---|---|"]
        for i in uncertain:
            size = f"{i['size_gb']} GB" if i["size_gb"] is not None else "需管理员查看"
            lines.append(f"| {i['name']} | {size} | {i.get('reason', '')} |")

    lines += [
        "",
        "## 不会碰的东西",
        "",
        "- 聊天记录（微信 / 钉钉 / 飞书）、浏览器收藏夹与密码",
        "- `Program Files` 里的程序本体、`C:\\Windows\\WinSxS` 系统组件",
        "- 桌面、文档、下载、图片等个人文件",
        "",
        "> 系统盘为 SSD 且开启 TRIM 时，删掉的文件无法恢复。拿不准的别删。",
        "",
    ]

    admin_targets = sorted({
        ADMIN_TARGET_KEYS[i["path"]]
        for i in report["items"]
        if i.get("needs_admin") and i.get("path") in ADMIN_TARGET_KEYS
    })
    if admin_targets:
        lines += [
            "## 下一步：需要管理员的部分",
            "",
            "上面标了「需管理员」的项目，用普通权限删不掉。生成一个右键脚本：",
            "",
            "```bash",
            "python scripts/make_admin_bat.py --targets " + ",".join(admin_targets),
            "```",
            "",
            "然后在 `reports/` 里找到 `admin_cleanup_*.bat`，**右键 → 以管理员身份运行**。",
            "",
        ]

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="C 盘体检（只读）")
    parser.add_argument("--fast", action="store_true", help="只看已知目标，不遍历 AppData")
    parser.add_argument("--no-pause", action="store_true", help="结束后不暂停")
    parser.add_argument("--out-dir", default=None, help="报告输出目录（默认 reports/）")
    args = parser.parse_args()

    if sys.platform != "win32":
        common.say("这个工具只能在 Windows 上运行。", "err")
        return 1

    is_admin = common.is_admin()
    common.say("C 盘体检 — 只看不动")
    if not is_admin:
        common.say("当前不是管理员，系统目录只能看到大小、无法删除。", "warn")

    report = build_report(is_admin, args.fast)

    out_dir = args.out_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports"
    )
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = os.path.join(out_dir, f"scan_{stamp}.json")
    md_path = os.path.join(out_dir, f"scan_{stamp}.md")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_markdown(report))

    s = report["summary"]
    common.say("")
    common.say(f"C 盘可用 {report['disk']['free_gb']} GB / 共 {report['disk']['total_gb']} GB")
    common.say(f"可安全清理：{s['safe_count']} 项，约 {s['safe_total_gb']} GB", "ok")
    common.say(f"需要你确认：{s['uncertain_count']} 项，约 {s['uncertain_total_gb']} GB", "warn")
    common.say("")
    common.say(f"报告：{json_path}")
    common.say(f"人类可读版：{md_path}")

    common.pause_if_interactive(not args.no_pause)
    return 0


if __name__ == "__main__":
    sys.exit(main())
