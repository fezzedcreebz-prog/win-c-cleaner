# 变更记录

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号按语义化。

---

## [1.3.0] — 2026-12-03

打包与持续集成。

### 新增

- `VERSION` + `pyproject.toml`：版本单一来源，元数据供工具读取
- `tools/build.py`：产出 `dist/win-cleanup-<版本>.zip`、`.tar.gz`、`SHA256SUMS.txt`
  - `--check` 模式校验产物：文件数、路径前缀、有无混入缓存、校验和是否匹配
- `tools/check_version.py`：校验 VERSION / pyproject.toml / CHANGELOG 三处版本一致
- `.github/workflows/ci.yml`
  - `test` 任务：Windows × Python 3.11/3.12/3.13 矩阵，跑四套测试（116 项）→ 打包 → 上传产物
  - `release` 任务：打 `v*` tag 时校验 VERSION 与 tag 一致，自动建 Release 并附产物

### 改进（真机实测后）

- **非管理员也能估算系统目录体积**：原来对 `Windows.old` 这类目录只输出"需管理员查看"，
  而它恰恰是最大的一块（实测 36.96 GB）。现在尽力扫描并标注"这是普通权限能读到的部分"
- **报告末尾直接给下一步命令**：需要管理员的项目会自动提示
  `python scripts/make_admin_bat.py --targets old_windows`
- **管理员脚本改用 robocopy**：`rd /s /q` 删几十万小文件极慢（实测 36 GB 跑 40 分钟还剩 18 GB），
  改成空目录镜像后 **3 分钟删完**

### 修复

- **CI 上因控制台编码崩溃**：GitHub Actions 的 Windows runner 默认不是 UTF-8 控制台，
  `check_version.py` 打印中文时抛 `UnicodeEncodeError`，三个 Python 版本的 CI 全挂在这一步。
  修法：所有入口脚本在启动时 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`，
  并在 workflow 里加 `PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1` 双保险
- **Python 3.11 编译失败**：`tools/md2html.py` 在 f-string 表达式里写了反斜杠（`re.sub(r'^\d+\.\s', ...)`），
  这是 Python 3.12 才允许的语法。已把正则提取到变量
- **测试假设了非管理员环境**：GitHub Actions 的 Windows runner 本身以管理员运行，
  `test_focus.py` 里"非管理员应被拒绝"的断言必然失败。改成按当前身份分支：
  管理员下验证"能正常执行"，非管理员下验证"被拒绝"

### 说明

**这不是一个 pip 包。** 它靠目录相对路径运行（`scripts/*.py` 会 `sys.path.insert` 找同目录的
`common.py`），改成 pip 可安装会破坏"右键直接运行"的用法，所以选择打包成 zip/tar.gz 分发。
`pyproject.toml` 只承担元数据和工具配置。

---

## [1.2.0] — 2026-12-03

进度提示与并发锁。

### 新增

- `common.Progress`：删大量文件时每 5000 个或每 5 秒输出一行进度
  （已处理数、累计 GB、耗时）；结束时无论多少都报一次总数
- `common.FileLock`：基于 `msvcrt` 的独占文件锁，进程退出自动释放，不会留死锁
- `clean.py` 启动即抢锁，抢不到退出码 **3** 并提示；`try/finally` 保证释放

### 修复

- **大目录删除期间屏幕无输出**：20 万文件要 44 秒，空白期会让用户以为卡死并强杀进程
- **两个实例可同时运行**：会重复统计、互相抢文件、空间对账错乱

### 测试

- 新增 `tests/test_concurrency.py`（8 项）：进度有输出、重复加锁被拒、双进程第二个退出码 3

---

## [1.1.2] — 2026-12-03

服务恢复的可用性改进（协作编辑合并）。

### 改进

- `clean.py` 的 `finally` 块不再只打印"已尝试启动"，而是比对实际启动结果：
  - 全部成功 → 打印"全部恢复"
  - 有失败 → 列出失败的服务名，并逐条给出需要手动执行的 `net start <服务名>`
  - 理由：清理完服务没起来，用户通常不知道该怎么办；直接给命令比给提示有用

---

## [1.1.1] — 2026-12-03

定向红队：按用户点名的四个高风险点逐一实测，并修掉测出来的门禁缺陷。

### 新增

- `tests/test_focus.py`：18 项定向测试
  - 中文 / 空格路径（判权、删除、JSON 往返、GBK 脚本）
  - 超大目录（3 万 / 20 万文件，实测耗时与内存）
  - 非管理员执行（含"篡改 needs_admin"的反向用例）
  - 手动篡改报告（真改一份报告再让 clean.py 跑）
- `docs/red-team-report.md`：红队测试报告（含 10 条改进建议）

### 修复

- **权限门禁依赖可篡改的报告字段**：`needs_admin` 被改成 `false` 后，普通用户仍能删
  `C:\Windows\Temp`（实测 35 → 3 个文件）。新增 `common.requires_admin(path)` 按路径判定，
  同时保留"报告声称需要就拒绝"的双保险，两者任一成立即拒绝
- `clean.py` 的 `execute()` 增加第二道闸：系统级路径但非管理员时逐项跳过

### 实测数字

| 场景 | 结果 |
|---|---|
| 20 万文件统计（带上限） | 2.6 秒，峰值内存 0.1 MB |
| 20 万文件删除 | 43.9 秒，零残留 |
| 篡改 needs_admin | 退出码 2，文件数 3 → 3 |
| 篡改路径指向 System32 | 拒绝，`System32\config` 完好 |

---

## [1.1.0] — 2026-12-03

红队测试版本：用恶意输入打自己，把"能保证"和"不敢保证"分开写清楚。

### 新增

- `tests/test_adversarial.py`：54 项红队用例，覆盖四类攻击
  - 路径骗术：前缀陷阱、路径遍历、UNC、设备路径、通配符、环境变量注入、零宽字符、全角斜杠
  - 目录联接绕过（真的创建 junction 指向 `System32` 并验证没被跟进去）
  - 报告污染：伪造 `safe_to_delete`、类型错误、字段缺失
  - 运行环境：目录不存在、只读文件、非交互终端
- `docs/limits.md`：有效范围说明书（能保证的 / 会拒绝的 / **已知盲区 10 条**）

### 修复（红队发现）

- **目录联接可绕过全部路径检查**：新增 `is_reparse_point()`，删除前逐项检查重解析点，
  是联接就跳过并报告；根目录是联接则整个拒绝
- **服务可能停在"已停止"状态**：`execute()` 改为 `try/finally`，中途异常或 Ctrl+C 也会恢复
- **TOCTOU 复核缺失**：删除每一项之前重新跑一次白名单校验和联接检查
- **非字符串路径会导致 `TypeError`**：`is_protected` / `is_delete_allowed` 前置类型检查
- **报告字段缺失会崩**：`pick_candidates` 对 `items` 类型、item 类型、`path` 类型逐层防御

### 测试

- 常规 36 项 + 红队 54 项 = **90 项检查**，全部通过

---

## [1.0.0] — 2026-12-03

首个可用版本。规则来自一次真实的清理事故复盘：
一台 Windows 11 机器从 8.34 GB 可用清到 62.66 GB，过程中踩了六个坑（见 `docs/case-study.md`）。

### 新增

- `SKILL.md`：给 AI 助手的技能入口（YAML frontmatter + 五步工作流）
- `ENGINEERING.md`：13 条工程纪律（安全 7 条、工程 6 条）
- `docs/case-study.md`：那次清理的完整复盘，含六个坑和四条铁律
- `scripts/common.py`：安全判定的唯一来源
  - 用户数据禁区识别（目录名精确匹配 + 前缀匹配，覆盖 `DingTalk_91` 这类带后缀的目录）
  - 缓存目录白名单（只认 10 个名字，其余一律当用户数据）
  - 删除路径白名单 + 前缀比较（防 `C:\Windows\Temp2` 被当成 `C:\Windows\Temp`）
  - SSD / TRIM / 待重启状态探测
- `scripts/scan.py`：只读扫描，产出 JSON + Markdown 双份报告
- `scripts/clean.py`：按报告清理，**默认演练**，`--yes` 才真删
- `scripts/checkup.py`：月度体检，秒级出结论
- `scripts/make_admin_bat.py`：生成 GBK 编码的管理员脚本
- `tests/test_safety.py`：36 项安全回归测试，裸跑不依赖 pytest

### 修复（相对初版骨架）

- `GUIDE-FOR-AI.md` 里写的 `clean.py --report xxx --confirm` 参数并不存在，现已实现真实的 `--report` / `--items` / `--yes`
- `clean.py` 原来完全信任报告文件里的路径，现在每一项都要过 `is_delete_allowed()` 白名单
- 补充了 SSD + TRIM 的显式警告（原骨架只提了一句"SSD 恢复不了"）
- 补充了"待重启时禁止删升级残留"的联动检查
- 删除临时文件时跳过会话级目录（`dsh-*`、`scoped_dir*`），避免删掉正在运行的程序的数据
- 中文 `.bat` 固定 GBK 编码，并在测试中断言

### 已知限制

- 浏览器缓存不在清理范围内（它与密码、收藏夹同在 `User Data` 树下，按 R4 一律不碰）
- 需要管理员权限的目标只能生成脚本交给用户运行，工具本身不提权
- `$Windows.~BT` 删除后可能被 Windows 重新下载，需要用户决定"装升级"还是"暂停更新"

---

## 计划中

- `--json` 输出模式，便于其他程序调用
- 清理前自动导出"将删清单"为 CSV，方便事后核对
- 对 `C:\Windows\Temp` 做占用进程识别（当前只做静默跳过）
