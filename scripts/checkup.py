"""
checkup.py — 月度体检（只读，秒级）

用法：
    python scripts/checkup.py
    python scripts/checkup.py --no-pause

只做两件事：看 C 盘剩余空间、快速估一下常见可清理项有多大。
不做完整扫描（那是 scan.py 的活），也不删任何东西（R1）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

QUICK_TARGETS = [
    ("你的临时文件", lambda: common.temp_dir()),
    ("系统临时文件", lambda: r"C:\Windows\Temp"),
    ("Windows 更新缓存", lambda: r"C:\Windows\SoftwareDistribution\Download"),
    ("系统升级残留包", lambda: r"C:\$Windows.~BT"),
    ("旧系统备份", lambda: r"C:\Windows.old"),
]

MIN_REPORT_MB = 100


def quick_scan() -> list[dict]:
    findings = []
    for label, getter in QUICK_TARGETS:
        path = getter()
        if not os.path.exists(path):
            continue
        size, estimated = common.dir_size(path, max_files=20000)
        if size < MIN_REPORT_MB * 1024 * 1024:
            continue
        findings.append({
            "name": label,
            "path": path,
            "size_gb": common.bytes_to_gb(size),
            "estimated": estimated,
        })
    return findings


def verdict(used_percent: float) -> tuple[str, bool]:
    if used_percent >= 90:
        return "空间很紧张，建议尽快清理", True
    if used_percent >= 80:
        return "空间偏紧，建议清理一次", True
    if used_percent >= 70:
        return "空间正常，暂时不用清理", False
    return "空间充足", False


def main() -> int:
    parser = argparse.ArgumentParser(description="C 盘月度体检（只读）")
    parser.add_argument("--no-pause", action="store_true", help="结束后不暂停")
    parser.add_argument("--out-dir", default=None, help="记录输出目录")
    args = parser.parse_args()

    if sys.platform != "win32":
        common.say("这个工具只能在 Windows 上运行。", "err")
        return 1

    total = common.total_bytes()
    free = common.free_bytes()
    used_percent = round((1 - free / max(total, 1)) * 100, 1)
    media = common.media_type()
    trim = common.trim_enabled()

    common.say("C 盘月度体检")
    common.say(f"  总容量：{common.bytes_to_gb(total)} GB")
    common.say(f"  剩余：  {common.bytes_to_gb(free)} GB（已用 {used_percent}%）")
    common.say(f"  系统盘：{media}，TRIM：{trim}")

    text, need_cleanup = verdict(used_percent)
    common.say(f"  判断： {text}", "warn" if need_cleanup else "ok")
    common.say("")

    findings = quick_scan()
    if findings:
        subtotal = round(sum(f["size_gb"] for f in findings), 2)
        common.say(f"常见可清理项 {len(findings)} 个，合计约 {subtotal} GB：")
        for f in findings:
            suffix = "（估算）" if f["estimated"] else ""
            common.say(f"  - {f['name']}：{f['size_gb']} GB{suffix}")
    else:
        common.say("没有发现明显可清理的内容。")

    if need_cleanup:
        common.say("")
        common.say("建议：跑一次完整扫描 → python scripts/scan.py")

    out_dir = args.out_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports"
    )
    os.makedirs(out_dir, exist_ok=True)
    record = {
        "checkup_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "disk": {
            "total_gb": common.bytes_to_gb(total),
            "free_gb": common.bytes_to_gb(free),
            "used_percent": used_percent,
        },
        "storage": {"media": media, "trim": trim},
        "need_cleanup": need_cleanup,
        "findings": findings,
    }
    path = os.path.join(out_dir, f"checkup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    common.say("")
    common.say(f"记录：{path}")

    common.pause_if_interactive(not args.no_pause)
    return 0


if __name__ == "__main__":
    sys.exit(main())
