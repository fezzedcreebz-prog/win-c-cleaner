"""
common.py — 安全判定的唯一来源

所有"能不能删"的判断都在这里。别在别的脚本里重复实现，否则规则会分叉。
规范见 ENGINEERING.md 的 R3 / R4 / R5 / R6 / R7。

只用标准库，Python 3.9+。
"""

from __future__ import annotations

import ctypes
import msvcrt
import os
import shutil
import subprocess
import sys
import time
import winreg

# 控制台编码兜底：GitHub Actions 的 Windows runner 默认不是 UTF-8，
# 一打印中文就 UnicodeEncodeError。这里强制把标准输出改成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ============================================================
# 一、路径规范化与父子判断
# ============================================================


def norm(path: str) -> str:
    """把路径规范化成可比较的形式：绝对路径 + 展开变量 + 去尾部分隔符 + 小写。"""
    if not path:
        return ""
    expanded = os.path.expandvars(os.path.expanduser(path))
    absolute = os.path.abspath(expanded)
    normalized = os.path.normpath(absolute)
    return os.path.normcase(normalized)


def is_under(path: str, root: str) -> bool:
    """path 是否在 root 之下（含 root 本身）。

    必须用 root + 分隔符 比较，否则 C:\\Windows\\Temp2 会被误判为在 C:\\Windows\\Temp 之下。
    """
    if not path or not root:
        return False
    p, r = norm(path), norm(root)
    if p == r:
        return True
    return p.startswith(r + os.sep)


def has_wildcard(path: str) -> bool:
    return any(ch in path for ch in "*?")


# FILE_ATTRIBUTE_REPARSE_POINT：目录联接（junction）、符号链接都带这个标记
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_reparse_point(path: str) -> bool:
    """是否为重解析点（junction / symlink / mount point）。

    这类目录"看起来"在允许的路径下，实际指向别处。删除时必须跳过，
    否则白名单形同虚设（可以在 Temp 里放一个指向 System32 的联接）。
    """
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1 or attrs is None:
            return False
        return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except Exception:
        return False


def is_safe_to_descend(path: str) -> bool:
    """可以安全进入/删除的判断：不是重解析点。"""
    return not is_reparse_point(path)


# ============================================================
# 二、用户数据禁区
# ============================================================

# 目录名命中这些词的，一律视为用户数据，禁止删除（不分大小写）
PROTECTED_DIR_NAMES = {
    "user data",
    "profiles",
    "wechat",
    "weixin",
    "xwechat",
    "wework",
    "dingtalk",
    "dingding",
    "feishu",
    "larkshell",
    "doubao",
    "qq",
    "tencent",
    "onedrive",
    "dropbox",
    "icould drive",
    "keychain",
}

# 目录名以这些前缀开头的，也视为用户数据（例：DingTalk_91、WeChatAppEx）
PROTECTED_NAME_PREFIXES = (
    "wechat",
    "weixin",
    "xwechat",
    "wework",
    "dingtalk",
    "dingding",
    "feishu",
    "larkshell",
    "doubao",
)

# 路径里出现这些片段，一律禁止删除
PROTECTED_PATH_PARTS = (
    "system volume information",
    "winsxs",
    os.path.join("windows", "system32"),
    os.path.join("windows", "syswow64"),
    os.path.join("windows", "assembly"),
    "program files",
    os.path.join("appdata", "roaming", "microsoft", "credentials"),
    os.path.join("appdata", "local", "microsoft", "credentials"),
)

# 用户个人文件夹（含中文与英文两种显示名）
USER_FOLDER_NAMES = {
    "desktop", "documents", "downloads", "pictures", "videos", "music",
    "桌面", "文档", "下载", "图片", "视频", "音乐",
    "onedrive",
}


def is_protected(path: str) -> tuple[bool, str]:
    """判断路径是否属于用户数据/系统关键区。返回 (是否保护区, 原因)。"""
    if not isinstance(path, str) or not path:
        return True, "路径缺失或类型不对"

    p = norm(path)
    parts = [seg.lower() for seg in p.split(os.sep) if seg]

    for name in parts:
        if name in PROTECTED_DIR_NAMES:
            return True, f"目录名 '{name}' 属于用户数据（聊天记录/浏览器配置等）"
        for prefix in PROTECTED_NAME_PREFIXES:
            if name.startswith(prefix):
                return True, f"目录名 '{name}' 以 '{prefix}' 开头，属于用户数据"

    for frag in PROTECTED_PATH_PARTS:
        if frag.lower() in p:
            return True, f"路径包含系统关键片段 '{frag}'"

    # 个人文件夹：只在其直接父目录是用户主目录时判定
    home = norm(os.path.expanduser("~"))
    for name in USER_FOLDER_NAMES:
        candidate = os.path.join(home, name)
        if is_under(p, candidate):
            return True, f"位于个人文件夹 '{name}' 内"

    return False, ""


# ============================================================
# 三、缓存白名单
# ============================================================

# 只有目录名完全等于这些之一的，才允许当作缓存删除
CACHE_DIR_NAMES = {
    "cache",
    "code cache",
    "gpucache",
    "shadercache",
    "temp",
    "cacheddata",
    "cachedextensionvsixs",
    "d3dscache",
    "webcache",
    "crashpad",
}


def is_cache_dirname(name: str) -> bool:
    return (name or "").strip().lower() in CACHE_DIR_NAMES


def is_cache_under_appdata(path: str) -> bool:
    """缓存目录必须是 AppData\\Local 或 AppData\\Roaming 的直接/间接子目录。"""
    local = os.path.join(os.path.expanduser("~"), "AppData", "Local")
    roaming = os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    p = norm(path)
    return is_under(p, local) or is_under(p, roaming)


# ============================================================
# 四、允许删除的根目录（白名单）
# ============================================================


def temp_dir() -> str:
    return os.path.expandvars(r"%TEMP%")


def allowed_delete_roots() -> list[str]:
    """返回所有允许删除内容的根目录（规范化后）。"""
    roots = [
        temp_dir(),
        r"C:\Windows\Temp",
        r"C:\Windows\SoftwareDistribution\Download",
        r"C:\$Windows.~BT",
        r"C:\Windows.old",
        r"C:\$WinREAgent",
    ]
    return [norm(r) for r in roots if r]


def is_delete_allowed(path: str) -> tuple[bool, str]:
    """删除前的总闸门。任何一项不满足都拒绝。

    返回 (是否允许, 原因)。
    """
    if not isinstance(path, str) or not path:
        return False, "路径缺失或类型不对"

    if has_wildcard(path):
        return False, "路径包含通配符，拒绝执行（R3）"

    protected, why = is_protected(path)
    if protected:
        return False, f"禁区：{why}（R4/R5）"

    p = norm(path)

    # 情况 A：落在固定的允许根目录内
    for root in allowed_delete_roots():
        if is_under(p, root):
            return True, f"位于允许的清理根目录 {root}"

    # 情况 B：AppData 下的纯缓存目录（名字必须在白名单里）
    if is_cache_under_appdata(p) and is_cache_dirname(os.path.basename(p)):
        return True, "AppData 下的标准缓存目录"

    return False, "不在允许删除的白名单内（R3）"


# ============================================================
# 五、权限与磁盘状态
# ============================================================


def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def free_bytes(drive: str = "C:\\") -> int:
    try:
        return shutil.disk_usage(drive).free
    except Exception:
        return 0


def total_bytes(drive: str = "C:\\") -> int:
    try:
        return shutil.disk_usage(drive).total
    except Exception:
        return 0


def bytes_to_gb(size: int) -> float:
    return round(size / (1024 ** 3), 2)


def dir_size(path: str, max_files: int | None = None) -> tuple[int, bool]:
    """统计目录大小。返回 (字节数, 是否为估算值)。"""
    total = 0
    count = 0
    truncated = False
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            if max_files is not None and count >= max_files:
                truncated = True
                break
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
                count += 1
            except OSError:
                pass
        if truncated:
            break
    return total, truncated


def trim_enabled() -> bool | None:
    """查询系统盘是否启用 TRIM。None 表示查不到。"""
    try:
        out = subprocess.run(
            ["fsutil", "behavior", "query", "DisableDeleteNotify"],
            capture_output=True, text=True, timeout=15,
            encoding="utf-8", errors="ignore",
        ).stdout
        if "NTFS DisableDeleteNotify = 0" in out:
            return True
        if "NTFS DisableDeleteNotify = 1" in out:
            return False
    except Exception:
        pass
    return None


def media_type() -> str:
    """尽力判断系统盘是 SSD 还是 HDD。查不到返回 unknown。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-PhysicalDisk -DeviceNumber 0).MediaType"],
            capture_output=True, text=True, timeout=25,
            encoding="utf-8", errors="ignore",
        ).stdout.strip()
        if out:
            return out.lower()
    except Exception:
        pass

    # 退路：从注册表里读磁盘型号，靠型号名猜
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\disk\Enum") as key:
            i = 0
            models = []
            while True:
                try:
                    models.append(str(winreg.EnumValue(key, i)[1]).lower())
                except OSError:
                    break
                i += 1
            joined = " ".join(models)
            if "nvme" in joined or "ssd" in joined:
                return "ssd"
            if "hdd" in joined or "hard disk" in joined:
                return "hdd"
    except Exception:
        pass

    # 再退一步：TRIM 开着的基本都是 SSD
    if trim_enabled() is True:
        return "ssd (推测)"
    return "unknown"


def reboot_pending() -> bool:
    """是否存在待重启的更新/升级（存在时不应删除升级残留）。"""
    keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    ]
    for sub in keys:
        for root in (winreg.HKEY_LOCAL_MACHINE,):
            try:
                with winreg.OpenKey(root, sub):
                    return True
            except OSError:
                continue
    return False


# ============================================================
# 六、服务联动
# ============================================================

UPDATE_SERVICES = ["wuauserv", "bits", "usosvc", "dosvc", "TrustedInstaller"]


def needs_service_stop(path: str) -> bool:
    p = norm(path)
    return is_under(p, r"C:\Windows\SoftwareDistribution") or is_under(p, r"C:\$Windows.~BT")


# 这些根目录下的操作一律需要管理员，不信任报告里的 needs_admin 字段
ADMIN_ONLY_ROOTS = [
    r"C:\Windows",
    r"C:\$Windows.~BT",
    r"C:\Windows.old",
    r"C:\$WinREAgent",
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
]


def requires_admin(path: str) -> bool:
    """从路径本身判断是否需要管理员（而不是读报告里的字段）。

    报告是外部文件，可以被手改。门禁不能建在可篡改的输入上。
    """
    if not isinstance(path, str) or not path:
        return True
    p = norm(path)
    return any(is_under(p, root) for root in ADMIN_ONLY_ROOTS)


def stop_services(names: list[str] | None = None) -> list[str]:
    stopped = []
    for svc in (names or UPDATE_SERVICES):
        try:
            r = subprocess.run(["net", "stop", svc], capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                stopped.append(svc)
        except Exception:
            pass
    return stopped


def start_services(names: list[str] | None = None) -> list[str]:
    started = []
    for svc in (names or UPDATE_SERVICES):
        try:
            r = subprocess.run(["net", "start", svc], capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                started.append(svc)
        except Exception:
            pass
    return started


# ============================================================
# 七、输出（避免代码页问题）
# ============================================================


def say(msg: str = "", level: str = "info") -> None:
    prefix = {
        "info": "",
        "ok": "[OK] ",
        "warn": "[!] ",
        "err": "[X] ",
        "ask": "[?] ",
    }.get(level, "")
    try:
        print(prefix + msg)
    except UnicodeEncodeError:
        print((prefix + msg).encode("ascii", "replace").decode("ascii"))


def pause_if_interactive(enabled: bool = True) -> None:
    """只有在交互式终端且未被禁用时才暂停，避免自动化环境卡死。"""
    if not enabled:
        return
    try:
        if sys.stdin and sys.stdin.isatty():
            input("按回车键关闭...")
    except Exception:
        pass


# ============================================================
# 八、进度提示
# ============================================================


class Progress:
    """删大量文件时的进度提示。

    为什么需要：20 万文件要跑 40 多秒，屏幕一片空白时用户会以为程序卡死，
    然后强杀进程——那反而更容易留下"删了一半"的状态。

    默认每 5000 个文件或每 5 秒打一行，避免刷屏。
    """

    def __init__(self, label: str = "", every_files: int = 5000, every_seconds: float = 5.0):
        self.label = label
        self.every_files = max(1, every_files)
        self.every_seconds = max(0.2, every_seconds)
        self.files = 0
        self.freed = 0
        self.started = time.monotonic()
        self._last_emit_files = 0
        self._last_emit_time = self.started
        self.emitted = 0

    def tick(self, files: int = 1, freed: int = 0) -> None:
        self.files += files
        self.freed += freed
        now = time.monotonic()
        if (
            self.files - self._last_emit_files >= self.every_files
            or now - self._last_emit_time >= self.every_seconds
        ):
            self._emit(now)

    def _emit(self, now: float | None = None) -> None:
        now = now or time.monotonic()
        elapsed = now - self.started
        say(
            f"  {self.label}已处理 {self.files} 个，"
            f"累计 {bytes_to_gb(self.freed)} GB，用时 {elapsed:.0f}s"
        )
        self._last_emit_files = self.files
        self._last_emit_time = now
        self.emitted += 1

    def done(self) -> None:
        """结束时报一次总数（少于阈值时也报，让用户知道确实处理完了）。"""
        if self.files == 0:
            return
        elapsed = time.monotonic() - self.started
        if self.emitted == 0 or self.files != self._last_emit_files:
            say(
                f"  {self.label}完成：共 {self.files} 个，"
                f"{bytes_to_gb(self.freed)} GB，用时 {elapsed:.1f}s"
            )


# ============================================================
# 九、并发锁
# ============================================================


class LockBusy(RuntimeError):
    """已有另一个实例在跑。"""


class FileLock:
    """基于 msvcrt 文件的独占锁。

    两个 clean.py 同时跑会互相干扰：重复统计、互相抢文件、空间对账错乱。
    进程退出（包括崩溃）时操作系统会自动释放，所以不会留下死锁。

    用法：
        with FileLock(path):
            ...
    """

    def __init__(self, path: str):
        self.path = path
        self._fh = None

    def acquire(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            fh.close()
            raise LockBusy(self.path)
        self._fh = fh

    def release(self) -> None:
        if not self._fh:
            return
        try:
            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()
        return False
