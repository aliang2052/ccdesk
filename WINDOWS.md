# CCDesk 兼容 Windows：方案与分工

目标：同一套代码在 Windows 10 1809+ / 11 上原生运行（不靠 WSL），Mac 上的行为完全不变。仍然只用 Python 标准库（3.11+），Windows 接口用 ctypes 调。

## 铁律
1. **Mac 路径不改。** 用 `if WIN:` 提前分流（`WIN = sys.platform == "win32"`），原来的语句、参数、顺序、报错文字原样留着。不顺手重构、不改名、不调格式。只有 Unix 才有的 import 用条件导入。
2. `tools/ptest.py .` 原有测试必须全部通过，不许改旧测试来迁就代码。
3. 出错不能让后台起不来：Windows 上某项能力拿不到时返回“没有/未知”，界面照常。拿不准某个进程是不是目标时，**绝不结束它**。
4. 不写“应该可以”。没在真 Windows 上跑过的，报告里明确写“未在 Windows 实测”。

## 分工（文件不重叠，不得改对方的文件）
| | Codex：终端 | 反重力：系统 |
|---|---|---|
| 新文件 | `plat.py` `conpty.py` `ipc.py` `tests/test_win_term.py` | `osapi.py` `start.cmd` `start.ps1` `.github/workflows/windows.yml` `tests/test_win_os.py` `tests/winsim.py` |
| 改 | `keeper.py` `term.py` `dshcli.py` `branch.py` `usage.py` | `server.py` `agy.py` `codex.py` `pi.py` `dsh.py` `nap.py` `tasks.py` `disk.py` `docs.py` `library.py` `look.py` `gitview.py` `agents.py` `spend.py` `share.py` `index.html` `tools/ptest.py` 及其余 |

`plat.py`（Codex 写，反重力可以按下面的签名调用，合并后才有）：
- `WIN: bool`
- `resolve(argv, env=None) -> list[str]`：按 PATH/PATHEXT 找到真正的程序；`.cmd/.bat` 安全地包成可执行的形式
- `kill_tree(pid, hard=False) -> bool`：只在 WIN 上用

## 共同的坑
- **编码**：中文 Windows 默认是 GBK。所有文本读写、subprocess 都要显式 `encoding="utf-8"`，或确保整个进程以 `-X utf8` 启动；`-I` 会忽略 PYTHONUTF8，自己拉起的 Python 子进程要带 `-X utf8`。
- 弹黑窗：后台拉起的控制台程序一律 `CREATE_NO_WINDOW`。
- `preexec_fn`、`pass_fds`、`start_new_session`、`os.getuid`、`os.confstr`、`os.umask` 语义、`strftime("%-d")`、对管道 `select`，在 Windows 上没有或不一样。
- `os.kill(pid, 0)` 在 Windows 上**不是探活，可能真的结束进程**（signal 0 等于 CTRL_C_EVENT，其他值直接 TerminateProcess）。必须换成 OpenProcess + GetExitCodeProcess/WaitForSingleObject。
- ctypes 必须写全 `argtypes/restype`，句柄用 `wintypes.HANDLE`，用完关闭；`use_last_error=True`。
- 进程号会被重复使用，结束进程前核对启动时间或命令。

## 阶段
1. 两边各自写完，Mac 全部测试通过，“假 Windows”导入检查通过
2. 合并到 `windows` 分支，交叉审查（Codex 审反重力的，反重力审 Codex 的）
3. 在真 Windows 上跑自动测试和界面实测，修到通过
4. 做免装 Python 的 Windows 压缩包
5. 用户确认后再并回主线
