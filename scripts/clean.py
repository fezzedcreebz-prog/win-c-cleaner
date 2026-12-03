"""
clean.py — 按扫描报告执行清理

用法：
    python scripts/clean.py                       # 默认：演练（不删任何东西）
    python scripts/clean.py --yes                 # 真删（仍会先打印清单）
    python scripts/clean.py --report reports/scan_xxx.json --items 1,3
    python scripts/clean.py --yes --no-pause

守则：
    R1 默认只读           → 不加 --yes 只演练
    R2 具体到条目         → 打印清单，支持 --items 选择
    R3 路径白名单         → 每一项都过 common.is_delete_allowed
    R6 不可恢复声明       → SSD + TRIM 时明确警告
    R7 联动检查           → 有待重启升级时拒绝删升级残留
    R11 事后对账          → 实际 vs 预估，偏差过大要报告
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

WHOLE_DIR_TARGETS = {
    common.norm(r"C:\$Windows.~BT"),
    common.norm(r"C:\Windows.old"),
    common.norm(r"C:\$WinREAgent"),
}

# 这些是"会话级"临时目录：里面有正在运行的程序，删了会当场故障
SKIP_TEMP_PATTERNS = ("dsh-", "scoped_dir", "pytest-")

DISCREPANCY_RATIO = 0.5


def load_report(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def pick_candidates(report: dict) -> list[dict]:
    """从报告里挑出候选：标记为 safe_to_delete 且通过白名单。

    报告是外部文件，可能被手改过或被程序写坏，所以这里对每个字段都要防御。
    """
    candidates: list[dict] = []
    items = report.get("items")
    if not isinstance(items, list):
        return candidates

    for item in items:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path:
            item["_blocked_reason"] = "路径缺失或类型不对"
            continue
        if item.get("safe_to_delete") is not True:
            continue
        allowed, why = common.is_delete_allowed(path)
        if not allowed:
            item["_blocked_reason"] = why
            continue
        candidates.append(item)
    return candidates


def parse_selection(raw: str | None, candidates: list[dict]) -> list[dict]:
    if not raw:
        return candidates
    chosen: list[dict] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        if token.isdigit():
            idx = int(token) - 1
            if 0 <= idx < len(candidates):
                chosen.append(candidates[idx])
        else:
            for item in candidates:
                if common.norm(item["path"]) == common.norm(token):
                    chosen.append(item)
    return chosen


def should_skip_entry(name: str) -> bool:
    low = name.lower()
    return any(low.startswith(p) for p in SKIP_TEMP_PATTERNS)


def _tree_stats(path: str) -> tuple[int, int]:
    """返回 (字节数, 文件数)。比 dir_size 多一个计数，用于进度显示。"""
    total = 0
    count = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
                count += 1
            except OSError:
                pass
    return total, count


def clear_directory(path: str, progress: "common.Progress | None" = None) -> tuple[int, list[str]]:
    """删除目录**内容**（保留目录本身）。返回 (释放字节数, 问题列表)。"""
    freed = 0
    problems: list[str] = []

    # 根目录本身如果是联接，一律拒绝：说明"允许的目录"被换成了通往别处的门
    if common.is_reparse_point(path):
        return 0, [f"目录是联接/符号链接，拒绝进入：{path}"]

    try:
        entries = list(os.scandir(path))
    except OSError as exc:
        return 0, [f"无法读取目录：{exc}"]

    for entry in entries:
        if should_skip_entry(entry.name):
            problems.append(f"跳过会话目录：{entry.name}")
            continue
        # 先判联接：junction 在 Windows 上既像目录又像链接，必须在删除前拦下
        if common.is_reparse_point(entry.path):
            problems.append(f"跳过联接/符号链接：{entry.name}")
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                size, count = _tree_stats(entry.path)
                shutil.rmtree(entry.path, ignore_errors=False)
                freed += size
                if progress:
                    progress.tick(files=count, freed=size)
            else:
                size = entry.stat().st_size
                os.remove(entry.path)
                freed += size
                if progress:
                    progress.tick(files=1, freed=size)
        except PermissionError:
            problems.append(f"被占用：{entry.name}")
        except OSError as exc:
            problems.append(f"删除失败：{entry.name}（{exc}）")
    if progress:
        progress.done()
    return freed, problems


def remove_whole_dir(path: str) -> tuple[int, list[str]]:
    size, _ = common.dir_size(path)
    try:
        shutil.rmtree(path, ignore_errors=False)
        return size, []
    except PermissionError:
        return 0, ["权限不足或文件被占用，请用管理员脚本处理"]
    except OSError as exc:
        return 0, [f"删除失败：{exc}"]


def find_latest_report() -> str | None:
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports")
    if not os.path.isdir(base):
        return None
    files = sorted(f for f in os.listdir(base) if f.startswith("scan_") and f.endswith(".json"))
    return os.path.join(base, files[-1]) if files else None


def print_list(items: list[dict]) -> None:
    common.say("将要处理：")
    for idx, item in enumerate(items, 1):
        size = item.get("size_gb")
        size_text = f"{size} GB" if isinstance(size, (int, float)) else "大小未知"
        common.say(f"  {idx}. {item.get('name')}  {size_text}")
        common.say(f"     {item.get('path')}")
        impact = item.get("impact")
        if impact:
            common.say(f"     影响：{impact}")


def preflight(report: dict, items: list[dict]) -> list[str]:
    """执行前的硬性检查，返回阻断原因列表。"""
    problems: list[str] = []
    storage = report.get("storage") or {}

    if storage.get("trim") is True:
        media = storage.get("media") or "unknown"
        common.say(f"注意：系统盘是 {media}，TRIM 已开启 —— 删掉的文件无法恢复。", "warn")
        common.say("")

    if storage.get("reboot_pending"):
        touches_upgrade = any(common.norm(i["path"]) in WHOLE_DIR_TARGETS for i in items)
        if touches_upgrade:
            problems.append("系统有待重启的更新，现在删升级残留会破坏升级流程（R7）。请重启后再来。")

    # 双保险：路径本身需要管理员，或者报告声称需要管理员，任一成立就拒绝
    needs_admin = any(
        common.requires_admin(i["path"]) or i.get("needs_admin") is True for i in items
    )
    if needs_admin and not common.is_admin():
        problems.append(
            "有系统级目标需要管理员权限（由路径判定 + 报告标记，两者任一即拒绝）。"
            "请用管理员脚本执行，见 make_admin_bat.py。"
        )

    return problems


def warn_discrepancy(log: list[dict]) -> None:
    for entry in log:
        estimated = entry["estimated_gb"] or 0
        actual = entry["actual_free_delta_gb"] or 0
        if estimated >= 1 and actual < estimated * DISCREPANCY_RATIO:
            common.say(
                f"  [提醒] {entry['name']}：预估 {estimated} GB，实际只腾出 {actual} GB，"
                f"可能有文件被占用（R11）",
                "warn",
            )


def write_log(report_path: str, before: int, after: int, log: list[dict]) -> None:
    out_dir = os.path.dirname(os.path.abspath(report_path))
    log_path = os.path.join(out_dir, f"clean_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    payload = {
        "clean_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "report": os.path.basename(report_path),
        "free_before_gb": common.bytes_to_gb(before),
        "free_after_gb": common.bytes_to_gb(after),
        "total_freed_gb": common.bytes_to_gb(after - before),
        "items": log,
    }
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    common.say(f"清理记录：{log_path}")


def execute(report_path: str, items: list[dict], pause: bool) -> int:
    before = common.free_bytes()
    needs_stop = any(common.needs_service_stop(i["path"]) for i in items)
    log: list[dict] = []
    stopped = False

    try:
        if needs_stop:
            common.say("停止 Windows 更新相关服务...")
            common.stop_services()
            stopped = True
            common.say("  已尝试停止（未运行的服务会跳过）")

        for item in items:
            path = item["path"]
            estimated = item.get("size_gb") or 0

            # 执行前复核：扫描到执行之间，路径可能被替换成联接（TOCTOU）
            allowed, why = common.is_delete_allowed(path)
            if not allowed:
                log.append({
                    "name": item.get("name"), "path": path, "mode": "skipped",
                    "estimated_gb": estimated, "reported_freed_gb": 0,
                    "actual_free_delta_gb": 0,
                    "problems": [f"执行前复核未通过：{why}"],
                })
                common.say(f"跳过 {item.get('name')}：{why}", "warn")
                continue
            if common.is_reparse_point(path):
                log.append({
                    "name": item.get("name"), "path": path, "mode": "skipped",
                    "estimated_gb": estimated, "reported_freed_gb": 0,
                    "actual_free_delta_gb": 0,
                    "problems": ["路径现在是联接/符号链接，已跳过"],
                })
                common.say(f"跳过 {item.get('name')}：路径是联接", "warn")
                continue

            # 第二道闸：系统级路径必须真的有管理员权限（不信报告的字段）
            if common.requires_admin(path) and not common.is_admin():
                log.append({
                    "name": item.get("name"), "path": path, "mode": "skipped",
                    "estimated_gb": estimated, "reported_freed_gb": 0,
                    "actual_free_delta_gb": 0,
                    "problems": ["系统级路径但当前不是管理员，已跳过"],
                })
                common.say(f"跳过 {item.get('name')}：需要管理员权限", "warn")
                continue

            is_whole = common.norm(path) in WHOLE_DIR_TARGETS
            item_before = common.free_bytes()
            common.say(f"清理 {item.get('name')} ...")

            if is_whole:
                freed, problems = remove_whole_dir(path)
            else:
                progress = common.Progress(label=f"{item.get('name')} ")
                freed, problems = clear_directory(path, progress=progress)

            actual = common.free_bytes() - item_before
            log.append({
                "name": item.get("name"),
                "path": path,
                "mode": "whole" if is_whole else "contents",
                "estimated_gb": estimated,
                "reported_freed_gb": common.bytes_to_gb(freed),
                "actual_free_delta_gb": common.bytes_to_gb(actual),
                "problems": problems[:20],
            })
            common.say(f"  实际腾出 {common.bytes_to_gb(actual)} GB")
            if problems:
                common.say(f"  有 {len(problems)} 个问题，例如：{problems[0]}", "warn")
    finally:
        # 不管中途成功、失败还是用户 Ctrl+C，服务都必须恢复（R7）
        if stopped:
            common.say("恢复 Windows 更新相关服务...")
            started = common.start_services()
            failed_svcs = [s for s in common.UPDATE_SERVICES if s not in started]
            if failed_svcs:
                common.say(f"  以下服务未能自动恢复：{', '.join(failed_svcs)}", "warn")
                common.say("  请手动恢复（在管理员命令行里逐条执行）：", "warn")
                for svc in failed_svcs:
                    common.say(f"    net start {svc}")
            else:
                common.say("  全部恢复")

    after = common.free_bytes()
    common.say("")
    common.say(f"本次共腾出 {common.bytes_to_gb(after - before)} GB")
    common.say(f"C 盘现在可用 {common.bytes_to_gb(after)} GB", "ok")

    warn_discrepancy(log)
    write_log(report_path, before, after, log)
    common.pause_if_interactive(pause)
    return 0


def lock_path() -> str:
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports", ".clean.lock"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="按报告清理 C 盘（默认只演练）")
    parser.add_argument("--report", default=None, help="扫描报告路径，默认取最新一份")
    parser.add_argument("--items", default=None, help="只处理指定条目，如 1,3 或完整路径")
    parser.add_argument("--yes", action="store_true", help="真正执行删除（不加则只演练）")
    parser.add_argument("--no-pause", action="store_true", help="结束后不暂停")
    args = parser.parse_args()

    if sys.platform != "win32":
        common.say("这个工具只能在 Windows 上运行。", "err")
        return 1

    # 并发保护：两个实例同时跑会重复统计、互相抢文件、空间对账错乱
    lock = common.FileLock(lock_path())
    try:
        lock.acquire()
    except common.LockBusy:
        common.say("已有另一个清理正在运行，本次退出（避免互相干扰）。", "err")
        common.say("如果确认没有在跑，等几秒再试；锁会在进程退出时自动释放。")
        return 3

    try:
        return run(args)
    finally:
        lock.release()


def run(args) -> int:
    report_path = args.report or find_latest_report()
    if not report_path or not os.path.exists(report_path):
        common.say("找不到扫描报告，请先运行：python scripts/scan.py", "err")
        return 1

    report = load_report(report_path)
    candidates = pick_candidates(report)
    selected = parse_selection(args.items, candidates)

    common.say(f"报告：{os.path.basename(report_path)}")
    common.say(f"候选 {len(candidates)} 项，本次处理 {len(selected)} 项")
    common.say("")

    if not selected:
        common.say("没有可处理的项目。", "warn")
        common.pause_if_interactive(not args.no_pause)
        return 0

    print_list(selected)

    blocked = [i for i in report.get("items", []) if i.get("_blocked_reason")]
    if blocked:
        common.say("")
        common.say("以下条目因安全规则被拒绝：", "warn")
        for item in blocked:
            common.say(f"  - {item.get('name')}：{item['_blocked_reason']}")

    problems = preflight(report, selected)
    if problems:
        common.say("")
        for p in problems:
            common.say(p, "err")
        common.say("已中止，没有删除任何东西。", "err")
        common.pause_if_interactive(not args.no_pause)
        return 2

    if not args.yes:
        common.say("")
        common.say("这是演练模式，没有删除任何东西。", "ok")
        common.say("确认无误后加 --yes 再跑一次。")
        common.pause_if_interactive(not args.no_pause)
        return 0

    return execute(report_path, selected, not args.no_pause)


if __name__ == "__main__":
    sys.exit(main())
