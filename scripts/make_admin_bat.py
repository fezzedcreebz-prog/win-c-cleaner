"""
make_admin_bat.py — 生成"右键以管理员身份运行"的清理脚本

为什么要单独生成一个 .bat，而不是自己提权：
    自我提权（ShellExecute runas）会被安全软件拦、需要用户点 UAC，且从非交互进程里经常失败。
    正确做法是把要做的事写成脚本，交给用户亲手右键运行（ENGINEERING.md R12）。

用法：
    python scripts/make_admin_bat.py --list
    python scripts/make_admin_bat.py --targets update_cache
    python scripts/make_admin_bat.py --targets update_cache,upgrade_leftover

产出的 .bat 是 **GBK (cp936)** 编码 —— cmd.exe 按系统代码页读文件，UTF-8 会乱码（R13）。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

TARGETS: dict[str, dict] = {
    "update_cache": {
        "label": "Windows 更新缓存",
        "path": r"C:\Windows\SoftwareDistribution\Download",
        "mode": "contents",
        "services": ["wuauserv", "bits", "usosvc", "dosvc", "TrustedInstaller"],
        "resume": ["wuauserv", "bits", "usosvc", "dosvc"],
        "impact": "已装好的更新不受影响，下次检查更新会重新下载",
    },
    "upgrade_leftover": {
        "label": "系统升级残留包",
        "path": r"C:\$Windows.~BT",
        "mode": "whole",
        "services": ["wuauserv", "usosvc", "TrustedInstaller"],
        "resume": ["wuauserv", "usosvc"],
        "impact": "等于放弃这次待安装的系统升级；没有待重启升级时才安全",
    },
    "old_windows": {
        "label": "旧系统备份 Windows.old",
        "path": r"C:\Windows.old",
        "mode": "whole",
        "services": ["wuauserv", "TrustedInstaller"],
        "resume": ["wuauserv"],
        "impact": "删掉后无法回退到升级前的系统版本",
    },
    "windows_temp": {
        "label": "系统临时文件",
        "path": r"C:\Windows\Temp",
        "mode": "contents",
        "services": [],
        "resume": [],
        "impact": "被占用的文件会跳过，不会强杀进程",
    },
}

BAT_TEMPLATE = r"""@echo off
chcp 936 >nul
title win-cleanup - {title}
set LOG=%~dp0admin-cleanup.log
echo ==================== >> "%LOG%"
echo ===== 开始 %date% %time% ===== >> "%LOG%"

echo ============================================================
echo  win-cleanup 管理员清理
echo  生成时间: {generated}
echo.
echo  将要处理：
{target_lines}
echo.
echo  窗口不要关，删完会提示。中途看起来"卡住"是在删大量小文件。
echo ============================================================
echo.

{stop_block}
{delete_block}
{start_block}
echo.
echo ===== 结束 %date% %time% ===== >> "%LOG%"
echo.
echo ============================================================
echo  完成。C 盘可用空间：
powershell -NoProfile -Command "$d=Get-PSDrive C; Write-Host ('  ' + [math]::Round($d.Free/1GB,2) + ' GB')"
echo ============================================================
echo.
echo  按任意键关闭。
pause >nul
"""


def stop_block(services: list[str]) -> str:
    if not services:
        return ""
    lines = ["echo [1/3] 停止相关服务..."]
    for svc in services:
        lines.append(f'net stop {svc} >> "%LOG%" 2>&1')
    lines.append("echo       完成")
    return "\n".join(lines)


def start_block(services: list[str]) -> str:
    if not services:
        return ""
    lines = ["echo.", "echo [3/3] 恢复服务..."]
    for svc in services:
        lines.append(f'net start {svc} >> "%LOG%" 2>&1')
    lines.append("echo       完成")
    return "\n".join(lines)


def delete_block(chosen: list[str]) -> str:
    lines = ["echo [2/3] 正在删除..."]
    for key in chosen:
        t = TARGETS[key]
        path = t["path"]
        lines.append(f'echo   处理：{t["label"]}')
        if t["mode"] == "whole":
            # rd /s /q 删几十万个小文件极慢（实测 36 GB 要一小时）。
            # robocopy 用空目录镜像清空，同样的量只要几分钟。
            lines.append(f'if exist "{path}" (')
            lines.append(f'    md "%TEMP%\\_wc_empty" 2>nul')
            lines.append(f'    robocopy "%TEMP%\\_wc_empty" "{path}" /MIR /R:0 /W:0 '
                         f'/NFL /NDL /NJH /NJS /NP >> "%LOG%" 2>&1')
            lines.append(f'    rd /s /q "{path}" >> "%LOG%" 2>&1')
            lines.append(f'    rd /s /q "%TEMP%\\_wc_empty" >nul 2>&1')
            lines.append(f'    if exist "{path}" (echo DELETE_FAILED {key} >> "%LOG%") '
                         f'else (echo DELETE_OK {key} >> "%LOG%")')
            lines.append(") else (")
            lines.append(f'    echo   目录不存在，跳过')
            lines.append(")")
        else:
            lines.append(f'if exist "{path}" (')
            lines.append(f'    del /f /s /q "{path}\\*.*" >> "%LOG%" 2>&1')
            lines.append(f'    for /d %%D in ("{path}\\*") do rd /s /q "%%D" >> "%LOG%" 2>&1')
            lines.append(f'    echo DELETE_DONE {key} >> "%LOG%"')
            lines.append(") else (")
            lines.append(f'    echo   目录不存在，跳过')
            lines.append(")")
    lines.append("echo       完成")
    return "\n".join(lines)


def build_bat(chosen: list[str]) -> str:
    services_stop: list[str] = []
    services_start: list[str] = []
    for key in chosen:
        for svc in TARGETS[key]["services"]:
            if svc not in services_stop:
                services_stop.append(svc)
        for svc in TARGETS[key]["resume"]:
            if svc not in services_start:
                services_start.append(svc)

    target_lines = "\n".join(
        f'echo    - {TARGETS[k]["label"]}  ^({TARGETS[k]["path"]}^)' for k in chosen
    )

    return BAT_TEMPLATE.format(
        title=datetime.now().strftime("%Y%m%d_%H%M"),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        target_lines=target_lines,
        stop_block=stop_block(services_stop),
        delete_block=delete_block(chosen),
        start_block=start_block(services_start),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成管理员清理脚本（GBK 编码）")
    parser.add_argument("--list", action="store_true", help="列出可用目标")
    parser.add_argument("--targets", default="update_cache", help="逗号分隔的目标名")
    parser.add_argument("--out-dir", default=None, help="输出目录，默认 reports/")
    args = parser.parse_args()

    if args.list:
        common.say("可用目标：")
        for key, t in TARGETS.items():
            common.say(f"  {key:16} {t['label']}  ->  {t['path']}")
            common.say(f"  {'':16} 影响：{t['impact']}")
        return 0

    chosen = [k.strip() for k in args.targets.split(",") if k.strip()]
    unknown = [k for k in chosen if k not in TARGETS]
    if unknown:
        common.say(f"未知目标：{', '.join(unknown)}。用 --list 查看可用目标。", "err")
        return 1

    # 安全校验：每个目标都必须过白名单（哪怕这里是管理员脚本，规则也不能破）
    for key in chosen:
        allowed, why = common.is_delete_allowed(TARGETS[key]["path"])
        if not allowed:
            common.say(f"目标 {key} 未通过安全校验：{why}", "err")
            return 1

    if common.reboot_pending() and any(k in ("upgrade_leftover", "old_windows") for k in chosen):
        common.say("检测到待重启的更新，现在删升级残留会破坏升级流程（R7）。请重启后再生成。", "err")
        return 1

    out_dir = args.out_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports"
    )
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(out_dir, f"admin_cleanup_{stamp}.bat")

    content = build_bat(chosen)
    # R13：必须 GBK，否则 cmd.exe 里全是乱码
    with open(path, "w", encoding="gbk", newline="\r\n") as f:
        f.write(content)

    common.say(f"已生成：{path}", "ok")
    common.say("")
    common.say("下一步：右键这个文件 → 以管理员身份运行 → 弹窗点「是」。")
    common.say("窗口里会显示进度，删完会报 C 盘可用空间。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
