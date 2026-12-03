"""
test_concurrency.py — 进度提示与并发锁

覆盖：
    1. 进度提示：删大量文件时必须周期性输出，不能一片空白
    2. 并发锁：已有实例在跑时，第二个实例必须退出（退出码 3），不许硬跑
    3. 锁可重入：同一进程重复 acquire 应报 LockBusy，释放后可再次获取

跑法：
    python tests/test_concurrency.py
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout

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
        print(f"  [PASS] {name} {detail}")
    else:
        FAILED.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def test_progress_output() -> None:
    print("\n[1] 进度提示")
    base = tempfile.mkdtemp(prefix="prog_")
    for i in range(120):
        with open(os.path.join(base, f"f{i}.tmp"), "w", encoding="utf-8") as f:
            f.write("x")

    progress = common.Progress(label="测试 ", every_files=10, every_seconds=0.05)
    buf = io.StringIO()
    with redirect_stdout(buf):
        clean.clear_directory(base, progress=progress)
    out = buf.getvalue()

    lines = [ln for ln in out.splitlines() if "已处理" in ln or "完成" in ln]
    check("有进度输出", len(lines) >= 2, f"({len(lines)} 行)")
    check("进度里带文件计数", any("120" in ln for ln in lines), f"({lines[-1] if lines else ''})")

    if os.path.isdir(base):
        shutil.rmtree(base, ignore_errors=True)


def test_lock_busy_in_process() -> None:
    print("\n[2] 同一进程重复加锁")
    path = os.path.join(tempfile.mkdtemp(prefix="lock_"), "x.lock")
    first = common.FileLock(path)
    first.acquire()
    try:
        second = common.FileLock(path)
        try:
            second.acquire()
            check("第二次加锁被拒绝", False, "(竟然成功了)")
        except common.LockBusy:
            check("第二次加锁被拒绝", True)
        finally:
            second.release()
    finally:
        first.release()

    third = common.FileLock(path)
    try:
        third.acquire()
        check("释放后可以重新获取", True)
    except common.LockBusy as exc:
        check("释放后可以重新获取", False, f"({exc})")
    finally:
        third.release()
        try:
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        except OSError:
            pass


def test_second_instance_rejected() -> None:
    print("\n[3] 两个进程同时跑 clean.py")
    lock_file = clean.lock_path()
    os.makedirs(os.path.dirname(lock_file), exist_ok=True)

    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys,time;sys.path.insert(0,r'%s');import common;"
         "l=common.FileLock(r'%s');l.acquire();print('LOCKED',flush=True);time.sleep(8)"
         % (os.path.join(ROOT, "scripts"), lock_file)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
    )
    try:
        line = holder.stdout.readline().strip() if holder.stdout else ""
        check("占锁进程已启动", line == "LOCKED", f"(got={line!r})")

        started = time.time()
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "clean.py"), "--no-pause"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=ROOT,
        )
        elapsed = time.time() - started
        out = (result.stdout or "") + (result.stderr or "")

        check("第二个实例退出码为 3", result.returncode == 3, f"(rc={result.returncode})")
        check("提示已有实例在跑", "另一个清理" in out or "已有" in out, f"({out.strip().splitlines()[:1]})")
        check("没有卡住等待", elapsed < 30, f"({elapsed:.1f}s)")
    finally:
        try:
            holder.terminate()
            holder.wait(timeout=10)
        except Exception:
            holder.kill()


def main() -> int:
    for fn in (test_progress_output, test_lock_busy_in_process, test_second_instance_rejected):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(f"用例异常：{fn.__name__}", False, f"({type(exc).__name__}: {exc})")

    print("\n" + "=" * 50)
    print(f"通过 {PASSED} 项，失败 {len(FAILED)} 项")
    if FAILED:
        for item in FAILED:
            print("  - " + item)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
