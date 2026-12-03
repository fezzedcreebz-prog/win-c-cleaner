# win-cleanup · Windows C 盘安全清理

> 给普通用户看的说明书。不需要懂技术，照着做就行。

**一句话**：它会先把 C 盘里能清理的东西列出来给你看，你点头它才动手；你的聊天记录、浏览器密码和收藏夹、个人文件，它一律不碰。

---

## 它怎么保证不乱删

不是靠"我相信它"，是靠三条写死在代码里的规则：

1. **不加参数跑，一个字节都不删** —— 只扫描、只出报告
2. **每个删除目标都要过白名单** —— 路径不在允许清单里、或者落在用户数据目录里，直接拒绝执行
3. **删完必须对账** —— 报告说腾出 9 GB，实际只腾出 1 GB，它会停下来告诉你哪里没删掉

详细的规则见 `SAFETY-RULES.md`，写代码的人看 `ENGINEERING.md`。

---

## 你需要什么

- Windows 10 或 11
- Python 3.9 以上（没装过？见文末"怎么装 Python"）
- 一个能读报告的 AI 助手（DeepSeek、Claude、ChatGPT 都行）

---

## 三步用法

### 第 1 步：体检（只看不动）

在这个文件夹里打开命令行，运行：

```
python scripts/scan.py
```

跑完会在 `reports\` 里生成两份报告：

- `scan_xxx.md` —— 直接双击用记事本打开就能看
- `scan_xxx.json` —— 给程序看的

**这一步不会删任何东西，可以放心跑。**

### 第 2 步：看报告，决定删什么

报告分三块：

| 分块 | 意思 |
|---|---|
| 可以安全删除 | 缓存、临时文件，删了软件会自己重建 |
| 需要你确认 | 可能是已卸载软件的残留，也可能是便携软件的数据，要你判断 |
| 不会碰的东西 | 聊天记录、浏览器数据、个人文件，列出来是为了让你安心 |

拿不准就把 `.md` 报告发给 AI，让它帮你逐条解释。

### 第 3 步：清理

先演练一遍（强烈建议）：

```
python scripts/clean.py
```

它会列出**将要删的每一项**，然后告诉你"这是演练模式，没有删除任何东西"。

确认没问题，再真删：

```
python scripts\clean.py --yes
```

只删其中几项：

```
python scripts\clean.py --items 1,3 --yes
```

---

## 系统级的东西（需要管理员）

Windows 更新缓存、系统升级残留包（`$Windows.~BT`）这类东西，普通权限删不掉。

**正确做法**是让工具生成一个脚本，你右键运行：

```
python scripts/make_admin_bat.py --targets update_cache
```

它会生成 `reports\admin_cleanup_xxx.bat`，然后你：

1. 右键这个 `.bat` 文件
2. 选"以管理员身份运行"
3. 弹出的窗口点"是"
4. 等它跑完，窗口里会报 C 盘剩余空间

> 为什么不是我直接帮你提权？因为 UAC 授权必须由人亲手点，程序自己提权会被系统拦、被安全软件杀。这是 Windows 的安全设计，绕不过去。

---

## 月度体检

```
python scripts/checkup.py
```

几秒钟跑完，告诉你 C 盘还剩多少、有没有明显能清的。建议每月一次。

---

## 常见问题

**Q：能清出多少？**
A：看情况。我实测过一台机器，从 8.34 GB 可用清到 62.66 GB，其中 31.9 GB 是系统升级残留包。日常轻度清理一般 2-5 GB。

**Q：删了会不会影响我正在用的软件？**
A：只会影响"下一次启动慢一点"，因为缓存要重建。但临时文件里如果有程序正在用的东西，脚本会跳过，不会强删。

**Q：为什么浏览器缓存不帮我清？**
A：因为浏览器的缓存和"收藏夹、密码"在同一个目录树下（`User Data`）。为了绝对不碰你的密码，我们连里面的缓存也不清——需要清的话请在浏览器自己的设置里清，那里有官方保证。

**Q：`$Windows.~BT` 删了又回来了？**
A：正常。只要系统还在推这个升级，Windows 会重新下载。想彻底不回来，要么把升级装上，要么用系统策略暂停更新。

**Q：清完发现某个软件不对了？**
A：先看 `reports\` 里的清理记录，找到和它相关的条目。大部分情况重新打开软件就会自愈。真丢东西了，把记录发给 AI 帮你分析。

---

## 怎么装 Python

1. 打开微软商店（Microsoft Store），搜 "Python"
2. 装 "Python 3.12"（或更新版本）
3. 装完在命令行里输入 `python --version`，能显示版本号就成了

---

## 开发者：测试、打包、发版

```bash
# 四套测试，共 116 项
python tests/test_safety.py        # 36 项：基本安全规则
python tests/test_adversarial.py   # 54 项：路径骗术、联接绕过、报告污染
python tests/test_focus.py         # 18 项：中文路径、超大目录、非管理员、篡改报告
python tests/test_concurrency.py   #  8 项：进度提示、并发锁

# 版本一致性（VERSION / pyproject.toml / CHANGELOG）
python tools/check_version.py

# 打包（产出 dist/ 下的 zip、tar.gz、SHA256SUMS.txt）
python tools/build.py
python tools/build.py --check      # 只校验产物
```

发版流程：改 `VERSION` → 在 `CHANGELOG.md` 顶部加一条 → 打 `v<版本>` tag → 推上去。
GitHub Actions 会自动跑测试、校验版本与 tag 一致、打包并建 Release。

> 这不是 pip 包。它靠目录相对路径运行，装到 site-packages 反而会坏，所以用 zip/tar.gz 分发。

---

## 许可

MIT，见 `LICENSE`。拿去改、拿去用、拿去商用都行，出事别找我。
