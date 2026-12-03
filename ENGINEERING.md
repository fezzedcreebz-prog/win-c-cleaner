# 工程纪律

> 这份文件规定的是**写这个工具时必须守的规矩**，不是给用户看的。
>
> 为什么要有它：清理工具和别的工具不一样——它写错了，用户丢的是数据，而且 SSD 上救不回来。
> 所以这里的规矩宁可僵化，也不留"这次特殊情况"的口子。

---

## 一、安全类（不可协商，改代码前先读）

### R1. 默认只读

脚本不加参数运行时，**只能扫描、只能报告，一个字节都不许删**。

- 删除必须显式开启：`--yes` 或逐项确认
- 不存在"默认帮我清干净"这种模式
- 新增任何破坏性动作，默认值一律是"不执行"

### R2. 删除必须具体到条目

- 用户说的"你看着办"不算授权
- 执行前要打印**逐项清单**（路径 + 大小 + 删了会怎样）
- `--yes` 也要先打印清单再执行，不许静默

### R3. 路径白名单 + 前缀校验

删除前必须同时满足：

1. 路径在 `ALLOWED_DELETE_ROOTS` 里（见 `scripts/common.py`）
2. 路径**规范化后**（`os.path.normpath` + `normcase`）落在白名单目录之下
3. 用 `path.startswith(root + os.sep)` 判断，**不能**用 `startswith(root)`（否则 `C:\Windows\Temp2` 会被当成 `C:\Windows\Temp`）
4. 路径里不允许出现通配符 `*` `?`
5. 不允许把用户输入或报告内容直接拼进路径再删

违反任意一条 → 拒绝执行并记录日志。

### R4. 数据与缓存分开

`AppData` 下只有名字**完全等于**以下之一的目录才算缓存：

```
Cache  Code Cache  GPUCache  ShaderCache  Temp
CachedData  CachedExtensionVSIXs  D3DSCache  WebCache
```

其他一律视为用户数据。**报告里出现"看起来像缓存"的目录也不能删**，只能建议用户自己搬走。

尤其注意：浏览器把收藏夹和密码放在 `AppData\Local\<厂商>\<产品>\User Data` 里，这个目录名字里没有 `cache`，不许碰。

### R5. 不动系统组件

- `C:\Windows\WinSxS`：只能用 `DISM /Online /Cleanup-Image /StartComponentCleanup`，代码里禁止手动删除
- `C:\Windows\System32`、`SysWOW64`、`Program Files`：禁止任何删除动作
- 注册表：本工具不碰

### R6. 删除前先说清"不可恢复"

检测到系统盘是 SSD 且 TRIM 开启时，执行前必须打印：

```
⚠ 你的系统盘是 SSD 且开启了 TRIM：删掉的文件无法恢复。
```

这句话不是免责声明，是事实提醒。不许省略。

### R7. 系统级操作的联动检查

删除以下目标前必须检查前置条件：

| 目标 | 前置检查 |
|---|---|
| `C:\$Windows.~BT`、`C:\Windows.old` | 是否有待重启的升级/更新（有则拒绝） |
| `SoftwareDistribution\Download` | 先停 5 个服务，删完恢复 |
| `C:\Windows\Temp` | 跳过被占用的文件，不许 `rd /s /q` 一把梭 |

---

## 二、工程类

### R8. 三段式 + 日志

`扫描 → 报告 → 执行` 三段分离，每段各自可以单独跑。
每次执行都写日志到 `reports/`，包含：时间、目标、预估大小、实际大小、失败原因。

### R9. 可重入

同一个脚本连跑三次：不报错、不重复删、不清空无关内容。
判断依据是"目录是否存在"和"内容是否存在"，不是内部状态变量。

### R10. 不吞错误

- `except Exception: pass` 一律视为 bug
- `ignore_errors=True` 只允许用在"删不掉也无所谓"的临时文件上
- 真正的删除失败必须出现在日志和输出里，说明是哪个文件、什么原因（占用 / 权限 / 只读）
- 失败率高（>5% 条目）时要主动提示用户"这次没删干净"

### R11. 事后对账

每次删除后：

1. 记录删除前后的可用空间
2. 计算 `实际腾出 / 预估大小`
3. 低于 0.5 → 判定"有东西没删掉"，必须查原因并报告

不许出现"报告说成功了但空间没变"的情况。

### R12. 权限分级，不假装提权

- 用户级操作：脚本自己完成
- 系统级操作：生成 GBK 编码的 `.bat`，由用户右键"以管理员身份运行"
- 代码里不许写 `Start-Process -Verb RunAs` 之类的自我提权逻辑（会被安全软件拦，也不可靠）
- 检测到非管理员却要执行系统级操作 → 明确告知，并给出管理员脚本

### R13. 编码固定

| 文件类型 | 编码 | 原因 |
|---|---|---|
| `.bat` | **GBK (cp936)** | cmd.exe 按系统代码页读文件，UTF-8 会乱码 |
| `.py` / `.md` / `.json` | UTF-8（无 BOM） | 通用 |
| 控制台输出 | 只用 ASCII 与常见符号 | 避免代码页不匹配导致乱码 |

生成 `.bat` 时必须显式 `encoding="gbk"`，并在测试里断言能按 GBK 解码。

---

## 三、代码规范

- 只用标准库（`os` `sys` `json` `shutil` `subprocess` `ctypes` `argparse`），不引入第三方依赖
- Python 3.9+，不写 2.x 兼容代码
- 不用 `shell=True`；`subprocess` 一律带 `timeout`
- 对外部命令的返回值要检查（`returncode`），不能只看有没有抛异常
- 单个函数不超过 50 行；超过就拆
- 所有"魔法字符串"（路径、服务名、目录名）集中放在 `scripts/common.py`
- 面向用户的输出用中文，面向开发者的日志可以用英文

---

## 四、测试

- `tests/test_safety.py` 必须能裸跑：`python tests/test_safety.py`（不依赖 pytest）
- 至少覆盖：
  1. 用户数据目录判定为禁删（浏览器 `User Data`、聊天软件目录）
  2. 白名单外路径被拒（`C:\Windows\System32`）
  3. 前缀陷阱（`C:\Windows\Temp2` 不能被当成 `C:\Windows\Temp`）
  4. 生成的 `.bat` 能按 GBK 解码
  5. 扫描目标清单里的每一项都能通过白名单校验
- 改了安全逻辑不补测试的 PR 一律不合

---

## 五、提交与发布

- 提交信息用中文或英文均可，但要说清"改了什么、为什么"
- **一个提交只做一件事**，不要把"加功能"和"修格式"混在一起
- 不许把 `reports/`、`dist/`、`__pycache__/`、个人路径、本机用户名提交进仓库（见 `.gitignore`）
- 发布前更新 `CHANGELOG.md`，版本号按语义化：修 bug 走 patch，加功能走 minor，改安全规则走 major

### 版本号必须三处一致

`VERSION` 文件、`pyproject.toml` 的 `version`、`CHANGELOG.md` 最新那条标题。
`python tools/check_version.py` 会校验，CI 里是必过项。

### 发版动作

1. 改 `VERSION`（例如 `1.3.0` → `1.4.0`）
2. `CHANGELOG.md` 顶部加一条 `## [1.4.0] — 日期`
3. 本地 `python tools/build.py && python tools/build.py --check`
4. `git tag v1.4.0 && git push --tags`
5. CI 自动：跑 116 项测试 → 校验版本与 tag 一致 → 打包 → 建 Release 并附产物

### CI 里必须跑的

| 检查 | 命令 |
|---|---|
| 版本一致 | `python tools/check_version.py` |
| 语法 | `python -m compileall -q scripts tools tests` |
| 四套测试 | `python tests/test_*.py` |
| 打包 | `python tools/build.py` |
| 产物校验 | `python tools/build.py --check` |

CI 挂在 Windows × Python 3.11/3.12/3.13 三个版本上跑。**Windows runner 是必须的**——
核心逻辑依赖 `winreg`、`msvcrt`、`ctypes.windll`，Linux 上连导入都会失败。

---

## 六、修改检查清单

改完代码，逐条打勾再提交：

- [ ] 不加参数运行，确认一个文件都没删
- [ ] `--dry-run` 输出与 `--yes` 的实际动作一致
- [ ] 用一份**伪造的报告**（路径指向 `C:\Windows\System32`）测试，确认被拒绝
- [ ] 断网/无管理员/目录不存在三种异常下，脚本给出人能看懂的话，不是 traceback
- [ ] 新增的删除目标已经加进 `ALLOWED_DELETE_ROOTS`
- [ ] `python tests/test_safety.py` 全绿
