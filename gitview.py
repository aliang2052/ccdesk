"""Git 改动查看与 worktree 切换模块（仅用标准库与 /usr/bin/git）。

看改动严格只读；不拼 shell，屏蔽仓库外部 diff/textconv/fsmonitor 配置。
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import disk
import osapi

WIN = sys.platform == "win32"
GIT = "git" if WIN else "/usr/bin/git"
TIMEOUT = 15
TREE_TIMEOUT = 300  # 新建、删除 worktree 要写整份文件，大仓库会久一些
MAX_FILES = 500
MAX_LINES = 6000
MAX_BYTES = 1_000_000
STATUS_TTL = 2.0
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_VOL_RE = re.compile(r"^/Volumes/[^/]+(?:/|$)")
_SAFE_WT_RE = re.compile(r"[/\\\s:*?\"<>|~^@{}]+")

_status_lock = threading.Lock()
_status_cache = {}  # real_dir -> (ts, data)

_repo_locks_guard = threading.Lock()
_repo_locks = {}  # main_root_real -> threading.Lock

_meta_lock = threading.Lock()
_meta_cache = {}  # real_dir -> {dir_mtime, git_path, git_mtime, head_path, head_mtime, info}


class Problem(Exception):
    pass


def _inside(path, root):
    if WIN:
        return osapi.win_inside(path, root)
    r = root.rstrip("/")
    return path == r or path.startswith(r + "/")


def _allowed_real(real):
    """realpath 是否落在现有 disk.py 允许的范围（个人目录、临时目录、外置卷）内。"""
    if WIN:
        if not osapi.win_plain(real):
            return False
        home_real = os.path.realpath(disk.HOME)
        tmp_real = os.path.realpath(tempfile.gettempdir())
        for base in (disk.HOME, home_real, tmp_real):
            if base and osapi.win_below(real, base):
                return True
        return osapi.win_drive(real) != (os.environ.get("SystemDrive") or "C:").upper() + "\\"
    home_real = os.path.realpath(disk.HOME)
    tmp_real = os.path.realpath(tempfile.gettempdir())
    for base in (disk.HOME, home_real, "/private/tmp", tmp_real):
        if base and _inside(real, base):
            return True
    if _VOL_RE.match(real):
        return True
    return False


def _validate_dir(raw, must_exist=True):
    """校验目录路径：必须是绝对路径或 ~ 开头，realpath 落在允许范围内。"""
    if not isinstance(raw, str) or not raw or "\0" in raw:
        raise Problem("路径无效")
    if WIN:
        if not (raw == "~" or raw.startswith(("~/", "~\\")) or osapi.win_isabs(raw)):
            raise Problem("路径无效")
    elif not (raw == "~" or raw.startswith("~/") or os.path.isabs(raw)):
        raise Problem("路径无效")
    try:
        full_p = disk.full(raw)
    except disk.Problem as e:
        raise Problem(str(e))
    if WIN and not osapi.win_plain(full_p):
        raise Problem("目录路径无效")
    if must_exist and not os.path.isdir(full_p):
        raise Problem("文件夹不存在：" + disk.short(full_p))
    real = os.path.realpath(full_p)
    if not _allowed_real(real):
        raise Problem("路径不在允许范围内")
    return real


def _validate_rel_path(root_real, rel):
    """校验仓库内相对路径，防止 .. 和符号链接逃逸。"""
    if not isinstance(rel, str) or not rel or "\0" in rel:
        raise Problem("文件路径无效")
    if WIN:
        if "\\" in rel or ":" in rel or rel.startswith("/") or rel.endswith("/") or "//" in rel:
            raise Problem("文件路径无效")
        parts = rel.split("/")
        if any(p in ("", ".", "..") or bool(osapi.win_valid_name(p)) for p in parts) or any(p.lower() == ".git" for p in parts):
            raise Problem("路径超出仓库范围")
    else:
        if rel.startswith("/") or rel.endswith("/") or "//" in rel:
            raise Problem("文件路径无效")
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts) or parts[0] == ".git":
            raise Problem("路径超出仓库范围")
    joined = os.path.join(root_real, rel)
    if WIN and (not osapi.win_below(joined, root_real) or ".git" in osapi.win_long(joined).lower().split("\\")):
        raise Problem("路径超出仓库范围")
    # 沿祖先目录向上找最近存在的目录，确保没有符号链接跳出仓库根
    cur = os.path.dirname(joined)
    while cur and not os.path.lexists(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if cur:
        cur_real = os.path.realpath(cur)
        if not _inside(cur_real, root_real):
            raise Problem("路径超出仓库范围")
    if os.path.lexists(joined):
        target_real = os.path.realpath(joined)
        if not _inside(target_real, root_real):
            raise Problem("路径超出仓库范围")
    return joined


def _git_env():
    env = dict(os.environ)
    for k in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_EXTERNAL_DIFF",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
    ):
        env.pop(k, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def _git_cmd(args):
    return [
        osapi._resolve_argv(["git.exe"])[0] if WIN else GIT,
        "-c", "core.quotepath=off",
        "-c", "core.fsmonitor=false",
        "--literal-pathspecs",
        *args,
    ]


def _run_git(cwd, args, timeout=TIMEOUT):
    try:
        if WIN:
            return subprocess.run(
                _git_cmd(args),
                cwd=cwd,
                env=_git_env(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                **osapi.nowindow_kw(),
            )
        return subprocess.run(
            _git_cmd(args),
            cwd=cwd,
            env=_git_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise Problem("Git 命令超时，请稍后重试")
    except OSError as e:
        raise Problem(f"无法执行 Git：{e.strerror or e}")


def _run_git_limited(cwd, args, max_bytes, timeout=TIMEOUT):
    """读取有限字节数的 git stdout，超过上限提前结束进程，避免超大 diff 占内存。"""
    if WIN:
        try:
            cmd = _git_cmd(args)
        except OSError as e:
            raise Problem(f"无法执行 Git：{e}")
    else:
        cmd = _git_cmd(args)
    try:
        if WIN:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=_git_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **osapi.nowindow_kw(),
            )
        else:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=_git_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
    except OSError as e:
        raise Problem(f"无法执行 Git：{e.strerror or e}")

    chunks = []
    total = 0
    truncated = False
    deadline = time.monotonic() + timeout
    try:
        while True:
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait(timeout=2)
                raise Problem("Git 命令超时，请稍后重试")
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                keep = max_bytes - (total - len(chunk))
                if keep > 0:
                    chunks.append(chunk[:keep])
                truncated = True
                proc.kill()
                break
            chunks.append(chunk)
        rem = max(0.5, deadline - time.monotonic())
        stderr = b""
        if not truncated:
            stderr = proc.stderr.read()
        proc.wait(timeout=rem)
        return proc.returncode, b"".join(chunks), stderr, truncated
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        raise Problem("Git 命令超时，请稍后重试")
    finally:
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass


def _repo_lock(main_root_real):
    with _repo_locks_guard:
        lk = _repo_locks.get(main_root_real)
        if lk is None:
            lk = _repo_locks[main_root_real] = threading.Lock()
        return lk


def _invalidate_cache(roots=()):
    with _status_lock:
        if not roots:
            _status_cache.clear()
            return
        real_roots = {os.path.realpath(r) for r in roots if r}
        for k in list(_status_cache):
            v = _status_cache[k][1]
            v_root = v.get("root") or ""
            v_root_real = os.path.realpath(disk.full(v_root)) if v_root else ""
            if k in real_roots or v_root_real in real_roots or any(_inside(k, r) for r in real_roots):
                _status_cache.pop(k, None)
    with _meta_lock:
        _meta_cache.clear()


def _toplevel(real_dir):
    r = _run_git(real_dir, ["rev-parse", "--is-inside-work-tree", "--show-toplevel"])
    if r.returncode != 0:
        return None
    lines = r.stdout.decode("utf-8", "replace").splitlines()
    if len(lines) < 2 or lines[0].strip() != "true":
        return None
    root_real = os.path.realpath(lines[1].strip())
    if not _allowed_real(root_real):
        return None
    return root_real


def _empty_tree_hash(root_real):
    if WIN:
        return EMPTY_TREE
    r = _run_git(root_real, ["hash-object", "-t", "tree", "/dev/null"])
    if r.returncode == 0:
        h = r.stdout.decode("ascii", "ignore").strip()
        if h:
            return h
    return EMPTY_TREE


def _parse_worktrees(root_real):
    r = _run_git(root_real, ["worktree", "list", "--porcelain", "-z"])
    if r.returncode != 0:
        return []
    raw = r.stdout
    entries = []
    cur = {}
    for token in raw.split(b"\x00"):
        if not token:
            if cur.get("worktree"):
                entries.append(cur)
                cur = {}
            continue
        s = token.decode("utf-8", "replace")
        k, _, v = s.partition(" ")
        if k == "worktree":
            if cur.get("worktree"):
                entries.append(cur)
                cur = {}
            cur["worktree"] = v
        elif k in ("HEAD", "branch", "prunable"):
            cur[k] = v
        elif k in ("detached", "bare"):
            cur[k] = True
    if cur.get("worktree"):
        entries.append(cur)

    trees = []
    for idx, e in enumerate(entries):
        wt_raw = e["worktree"]
        exists = os.path.isdir(wt_raw)
        wt_real = os.path.realpath(wt_raw) if exists else os.path.normpath(wt_raw)
        b_ref = e.get("branch", "")
        if b_ref.startswith("refs/heads/"):
            b_name = b_ref[len("refs/heads/"):]
        elif e.get("bare"):
            b_name = "(bare)"
        elif e.get("detached"):
            oid = e.get("HEAD", "")
            b_name = oid[:7] if oid and oid != "0" * len(oid) else "(detached)"
        else:
            b_name = ""
        trees.append({
            "path": disk.short(wt_real),
            "name": os.path.basename(wt_real) or wt_real,
            "branch": b_name,
            "main": idx == 0,
            "here": osapi.win_eq(wt_real, root_real) if WIN else wt_real == root_real,
            "missing": bool(e.get("prunable")) or not exists,
            "_raw": wt_raw,
            "_real": wt_real,
            "_ref": b_ref,
        })
    return trees


def _parse_status_v2(raw):
    """解析 git status --porcelain=v2 -z --branch --untracked-files=all。"""
    tokens = raw.split(b"\x00")
    branch_oid = ""
    branch_head = ""
    ahead = 0
    behind = 0
    files = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        s = tok.decode("utf-8", "replace")
        if s.startswith("# "):
            rest = s[2:]
            if rest.startswith("branch.oid "):
                branch_oid = rest[len("branch.oid "):]
            elif rest.startswith("branch.head "):
                branch_head = rest[len("branch.head "):]
            elif rest.startswith("branch.ab "):
                ab = rest[len("branch.ab "):].split()
                if len(ab) >= 2:
                    try:
                        ahead = abs(int(ab[0]))
                        behind = abs(int(ab[1]))
                    except ValueError:
                        pass
            continue
        if s.startswith("? "):
            path = s[2:]
            files.append({"path": path, "old": "", "st": "U", "staged": False, "add": 0, "del": 0, "bin": False})
        elif s.startswith("1 "):
            parts = s.split(" ", 8)
            if len(parts) < 9:
                continue
            xy, path = parts[1], parts[8]
            x, y = xy[0], xy[1]
            staged = x != "."
            if y == "D" or x == "D":
                st = "D"
            elif x == "A":
                st = "A"
            else:
                st = "M"
            files.append({"path": path, "old": "", "st": st, "staged": staged, "add": 0, "del": 0, "bin": False})
        elif s.startswith("2 "):
            parts = s.split(" ", 9)
            orig = tokens[i].decode("utf-8", "replace") if i < n else ""
            i += 1
            if len(parts) < 10:
                continue
            xy, path = parts[1], parts[9]
            x, y = xy[0], xy[1]
            staged = x != "."
            if x == "R" or y == "R":
                st = "R"
            elif y == "D":
                st = "D"
            else:
                st = "A"
            files.append({"path": path, "old": orig, "st": st, "staged": staged, "add": 0, "del": 0, "bin": False})
        elif s.startswith("u "):
            parts = s.split(" ", 10)
            if len(parts) < 11:
                continue
            path = parts[10]
            files.append({"path": path, "old": "", "st": "C", "staged": False, "add": 0, "del": 0, "bin": False})

    has_head = branch_oid not in ("", "(initial)")
    detached = branch_head == "(detached)"
    if detached:
        branch = branch_oid[:7] if branch_oid and branch_oid != "(initial)" else "HEAD"
    else:
        branch = branch_head
    return {
        "has_head": has_head,
        "branch": branch,
        "detached": detached,
        "ahead": ahead,
        "behind": behind,
        "files": files,
    }


def _parse_numstat_z(raw):
    """解析 git diff --numstat -z，返回 {new_path: (add, del, is_bin, old_path)}。"""
    tokens = raw.split(b"\x00")
    stats = {}
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        parts = tok.split(b"\t", 2)
        if len(parts) < 3:
            continue
        a_b, d_b, p_b = parts
        is_bin = a_b == b"-" or d_b == b"-"
        add = 0 if is_bin else int(a_b) if a_b.isdigit() else 0
        dele = 0 if is_bin else int(d_b) if d_b.isdigit() else 0
        if p_b == b"":
            # 改名/复制：<add>\t<del>\t\0<old>\0<new>\0
            old_p = tokens[i].decode("utf-8", "replace") if i < n else ""
            new_p = tokens[i + 1].decode("utf-8", "replace") if i + 1 < n else ""
            i += 2
            if new_p:
                stats[new_p] = (add, dele, is_bin, old_p)
        else:
            p = p_b.decode("utf-8", "replace")
            stats[p] = (add, dele, is_bin, "")
    return stats


def _looks_binary(data):
    return b"\x00" in data[:8192] or b"\x00" in data


def _count_untracked(root_real, rel_path):
    """在 1MB 内统计未跟踪文件的行数和是否二进制。"""
    try:
        full_p = _validate_rel_path(root_real, rel_path)
    except Problem:
        return 0, False
    try:
        if os.path.islink(full_p):
            return 1, False
        st = os.stat(full_p)
    except OSError:
        return 0, False
    if not os.path.isfile(full_p) or st.st_size == 0:
        return 0, False
    try:
        if st.st_size > MAX_BYTES:
            with open(full_p, "rb") as f:
                head = f.read(8192)
            return 0, b"\x00" in head
        with open(full_p, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError:
        return 0, False
    if _looks_binary(data):
        return 0, True
    lines = data.count(b"\n") + (0 if data.endswith(b"\n") else 1)
    return lines, False


def _sort_key(item):
    p = item["path"]
    d, _, name = p.rpartition("/")
    return (d.lower(), name.lower(), p)


def _public_trees(trees):
    return [
        {
            "path": t["path"],
            "name": t["name"],
            "branch": t["branch"],
            "main": t["main"],
            "here": t["here"],
            "missing": t["missing"],
        }
        for t in trees
    ]


def _status_uncached(real_dir):
    root_real = _toplevel(real_dir)
    if not root_real:
        return {
            "repo": False,
            "root": "",
            "branch": "",
            "detached": False,
            "ahead": 0,
            "behind": 0,
            "files": [],
            "add": 0,
            "del": 0,
            "more": 0,
            "trees": [],
            "v": "none",
        }

    st_res = _run_git(
        root_real,
        ["status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all"],
    )
    if st_res.returncode != 0:
        err = (st_res.stderr.decode("utf-8", "replace").strip().splitlines() or ["读取 Git 状态失败"])[-1][:200]
        raise Problem(err)
    parsed = _parse_status_v2(st_res.stdout)

    base_ref = "HEAD" if parsed["has_head"] else _empty_tree_hash(root_real)
    ns_res = _run_git(
        root_real,
        ["-c", "diff.external=", "diff", "--numstat", "-z", "-M", "--no-ext-diff", "--no-textconv", "--no-color", base_ref],
    )
    numstats = _parse_numstat_z(ns_res.stdout) if ns_res.returncode == 0 else {}

    files = parsed["files"]
    files.sort(key=_sort_key)
    more = max(0, len(files) - MAX_FILES)
    shown = files[:MAX_FILES]

    for f in shown:
        p = f["path"]
        if f["st"] == "U":
            add_n, is_bin = _count_untracked(root_real, p)
            f["add"] = add_n
            f["del"] = 0
            f["bin"] = is_bin
        elif p in numstats:
            add_n, del_n, is_bin, old_p = numstats[p]
            f["add"] = add_n
            f["del"] = del_n
            f["bin"] = is_bin
            if old_p and not f["old"]:
                f["old"] = old_p

    total_add = sum(f["add"] for f in shown)
    total_del = sum(f["del"] for f in shown)
    trees = _public_trees(_parse_worktrees(root_real))

    out = {
        "repo": True,
        "root": disk.short(root_real),
        "branch": parsed["branch"],
        "detached": parsed["detached"],
        "ahead": parsed["ahead"],
        "behind": parsed["behind"],
        "files": shown,
        "add": total_add,
        "del": total_del,
        "more": more,
        "trees": trees,
    }
    raw_v = repr(out).encode("utf-8", "surrogatepass")
    out["v"] = hashlib.md5(raw_v).hexdigest()[:16]
    return out


def status(raw_dir, fresh=False):
    """GET /api/git?dir=：2 秒内同目录复用缓存。"""
    real_dir = _validate_dir(raw_dir)
    now = time.monotonic()
    if not fresh:
        with _status_lock:
            hit = _status_cache.get(real_dir)
            if hit and now - hit[0] < STATUS_TTL:
                return hit[1]
    data = _status_uncached(real_dir)
    with _status_lock:
        if len(_status_cache) > 128:
            oldest = sorted(_status_cache.items(), key=lambda kv: kv[1][0])[:32]
            for k, _ in oldest:
                _status_cache.pop(k, None)
        _status_cache[real_dir] = (time.monotonic(), data)
    return data


def _diff_untracked(root_real, rel_path, full_p):
    if os.path.islink(full_p):
        try:
            target = os.readlink(full_p)
        except OSError:
            target = ""
        lines = [["+", None, 1, target]] if target else []
        hunks = [{"head": "@@ -0,0 +1,1 @@", "lines": lines}] if lines else []
        return {
            "path": rel_path,
            "old": "",
            "st": "U",
            "bin": False,
            "big": False,
            "hunks": hunks,
            "add": len(lines),
            "del": 0,
        }
    if not os.path.isfile(full_p):
        return {"path": rel_path, "old": "", "st": "U", "bin": False, "big": False, "hunks": [], "add": 0, "del": 0}
    try:
        with open(full_p, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise Problem(f"读取文件失败：{e.strerror or e}")
    if _looks_binary(data):
        return {"path": rel_path, "old": "", "st": "U", "bin": True, "big": False, "hunks": [], "add": 0, "del": 0}
    big = len(data) > MAX_BYTES
    if big:
        data = data[:MAX_BYTES]
    if not data:
        return {"path": rel_path, "old": "", "st": "U", "bin": False, "big": False, "hunks": [], "add": 0, "del": 0}

    ends_nl = data.endswith(b"\n")
    raw_lines = data.split(b"\n")
    if ends_nl:
        raw_lines.pop()
    if len(raw_lines) > MAX_LINES:
        big = True
        raw_lines = raw_lines[:MAX_LINES]

    lines = []
    for idx, b_line in enumerate(raw_lines, 1):
        if b_line.endswith(b"\r"):
            b_line = b_line[:-1]
        lines.append(["+", None, idx, b_line.decode("utf-8", "replace")])
    if not ends_nl and not big and lines:
        lines.append(["\\", None, None, "文件末尾无换行"])

    hunks = [{"head": f"@@ -0,0 +1,{len(raw_lines)} @@", "lines": lines}] if lines else []
    return {
        "path": rel_path,
        "old": "",
        "st": "U",
        "bin": False,
        "big": big,
        "hunks": hunks,
        "add": len(raw_lines),
        "del": 0,
    }


def _parse_unified_diff(raw, truncated_bytes):
    """解析标准 unified diff 输出。"""
    if not raw:
        return False, truncated_bytes, [], 0, 0
    raw_lines = raw.split(b"\n")
    if raw.endswith(b"\n"):
        raw_lines.pop()

    hunks = []
    cur_hunk = None
    old_no = 0
    new_no = 0
    add_n = 0
    del_n = 0
    is_bin = False
    big = bool(truncated_bytes)
    total_lines = 0
    in_hunk = False

    for b_line in raw_lines:
        if b_line.endswith(b"\r"):
            b_line = b_line[:-1]
        text = b_line.decode("utf-8", "replace")

        if not in_hunk:
            if text.startswith("Binary files ") or text == "GIT binary patch":
                is_bin = True
                break
            m = _HUNK_RE.match(text)
            if m:
                old_no = int(m.group(1))
                new_no = int(m.group(3))
                cur_hunk = {"head": text, "lines": []}
                hunks.append(cur_hunk)
                in_hunk = True
            continue

        m = _HUNK_RE.match(text)
        if m:
            old_no = int(m.group(1))
            new_no = int(m.group(3))
            cur_hunk = {"head": text, "lines": []}
            hunks.append(cur_hunk)
            continue

        if text.startswith("diff --git "):
            in_hunk = False
            continue

        if total_lines >= MAX_LINES:
            big = True
            break

        if text.startswith("+"):
            cur_hunk["lines"].append(["+", None, new_no, text[1:]])
            new_no += 1
            add_n += 1
            total_lines += 1
        elif text.startswith("-"):
            cur_hunk["lines"].append(["-", old_no, None, text[1:]])
            old_no += 1
            del_n += 1
            total_lines += 1
        elif text.startswith(" "):
            cur_hunk["lines"].append([" ", old_no, new_no, text[1:]])
            old_no += 1
            new_no += 1
            total_lines += 1
        elif text.startswith("\\"):
            cur_hunk["lines"].append(["\\", None, None, "文件末尾无换行"])

    if is_bin:
        return True, False, [], 0, 0
    return False, big, hunks, add_n, del_n


def diff(raw_dir, rel_path):
    """GET /api/gitdiff?dir=&path=：对比 HEAD 与工作区（合并暂存与未暂存）。"""
    real_dir = _validate_dir(raw_dir)
    root_real = _toplevel(real_dir)
    if not root_real:
        raise Problem("这个文件夹不在 Git 仓库里")
    full_p = _validate_rel_path(root_real, rel_path)

    # 先通过 status 识别文件状态（未跟踪、改名、删除、冲突等）
    st_res = _run_git(
        root_real,
        ["status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all"],
    )
    if st_res.returncode != 0:
        raise Problem("读取 Git 状态失败")
    parsed = _parse_status_v2(st_res.stdout)
    match = next((f for f in parsed["files"] if f["path"] == rel_path), None)

    st = match["st"] if match else "M"
    old_path = match["old"] if match else ""
    if old_path:
        _validate_rel_path(root_real, old_path)

    if st == "U":
        return _diff_untracked(root_real, rel_path, full_p)

    base_ref = "HEAD" if parsed["has_head"] else _empty_tree_hash(root_real)
    path_args = [old_path, rel_path] if (old_path and old_path != rel_path) else [rel_path]
    args = [
        "-c", "diff.external=",
        "-c", "core.pager=cat",
        "diff",
        "-M",
        "-U3",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        base_ref,
        "--",
        *path_args,
    ]
    code, out, err, truncated = _run_git_limited(root_real, args, MAX_BYTES + 262144)
    if code != 0 and not truncated:
        msg = (err.decode("utf-8", "replace").strip().splitlines() or ["读取差异失败"])[-1][:200]
        raise Problem(msg)

    is_bin, big, hunks, add_n, del_n = _parse_unified_diff(out, truncated)
    return {
        "path": rel_path,
        "old": old_path,
        "st": st,
        "bin": is_bin,
        "big": big,
        "hunks": hunks,
        "add": add_n,
        "del": del_n,
    }


def safe_worktree_name(branch):
    """将分支名转换为安全的 worktree 目录名（/ 等替换为 -）。"""
    return _SAFE_WT_RE.sub("-", branch.strip()).strip(".-")


def _worktree_add(root_real, main_root_real, trees, branch):
    if not isinstance(branch, str):
        raise Problem("请输入分支名")
    branch = branch.strip()
    if not branch or len(branch) > 200 or any(ord(c) < 32 for c in branch):
        raise Problem("分支名不合法")
    if branch.startswith("-"):
        raise Problem("分支名不能以 - 开头")

    chk = _run_git(root_real, ["check-ref-format", "--branch", branch])
    if chk.returncode != 0:
        raise Problem("分支名不合法：" + branch)

    safe = safe_worktree_name(branch)
    if not safe or safe in (".", ".."):
        raise Problem("分支名无法生成有效目录名")

    container = main_root_real + "-worktrees"
    target = os.path.join(container, safe)
    if WIN and (osapi.win_valid_name(safe) or not osapi.win_plain(target, fixed=True)):
        raise Problem("目标路径无效")
    if not _allowed_real(os.path.realpath(os.path.dirname(container))):
        raise Problem("目标路径不在允许范围内")

    # 检查分支是否已被别的 worktree 检出
    want_ref = "refs/heads/" + branch
    for t in trees:
        if t["_ref"] == want_ref:
            raise Problem(f"分支 {branch} 已在目录 {t['path']} 中检出")

    if os.path.lexists(target):
        raise Problem(f"目录已存在：{disk.short(target)}")

    has_local = _run_git(root_real, ["show-ref", "--verify", "--quiet", want_ref]).returncode == 0
    has_origin = (
        not has_local
        and _run_git(root_real, ["show-ref", "--verify", "--quiet", "refs/remotes/origin/" + branch]).returncode == 0
    )

    if not has_local and not has_origin:
        has_head = _run_git(root_real, ["rev-parse", "--verify", "--quiet", "HEAD"]).returncode == 0
        if not has_head:
            raise Problem("仓库还没有任何提交，请先提交一次再新建 worktree")

    created_container = False
    if not os.path.exists(container):
        try:
            os.makedirs(container, exist_ok=True)
            created_container = True
        except OSError as e:
            raise Problem(f"无法创建目录：{e.strerror or e}")

    if has_local:
        args = ["worktree", "add", "--", target, branch]
    elif has_origin:
        args = ["worktree", "add", "--track", "-b", branch, "--", target, "origin/" + branch]
    else:
        args = ["worktree", "add", "-b", branch, "--", target, "HEAD"]

    res = _run_git(root_real, args, timeout=TREE_TIMEOUT)
    if res.returncode != 0:
        if created_container:
            try:
                os.rmdir(container)
            except OSError:
                pass
        err = (res.stderr.decode("utf-8", "replace").strip().splitlines() or ["新建 worktree 失败"])[-1][:200]
        raise Problem("新建 worktree 失败：" + err)

    target_real = os.path.realpath(target)
    _invalidate_cache([root_real, main_root_real, target_real])
    return {
        "ok": True,
        "path": disk.short(target_real),
        "branch": branch,
        "message": f"已新建 worktree：{branch}",
    }


def _worktree_remove(main_root_real, trees, raw_path, force, running_dirs_fn):
    if not isinstance(raw_path, str) or not raw_path or "\0" in raw_path:
        raise Problem("路径无效")
    try:
        norm_p = disk.full(raw_path)
    except disk.Problem as e:
        raise Problem(str(e))
    if WIN and not osapi.win_plain(norm_p, fixed=True):
        raise Problem("路径无效")
    real_p = os.path.realpath(norm_p) if os.path.exists(norm_p) else norm_p

    hit = None
    for t in trees:
        if WIN:
            if osapi.win_eq(t["_real"], real_p) and osapi.win_eq(t["_raw"], norm_p):
                if (not _allowed_real(t["_raw"]) or not osapi.win_plain(t["_real"]) or
                        os.path.exists(norm_p) and not os.path.samefile(norm_p, t["_raw"])):
                    raise Problem("路径不在允许范围内")
                hit = t
                break
        elif t["_real"] == real_p or os.path.normpath(t["_raw"]) == norm_p or t["path"] == disk.short(real_p):
            hit = t
            break
    if not hit:
        raise Problem("这个目录不是当前仓库的 worktree，不能删除")
    if hit["main"]:
        raise Problem("不能删除主仓库目录")

    # 检查是否有对话正在此 worktree 内运行
    if running_dirs_fn:
        for rdir in running_dirs_fn() or ():
            if not isinstance(rdir, str) or not rdir:
                continue
            try:
                rr = os.path.realpath(disk.full(rdir))
            except (disk.Problem, OSError):
                continue
            if _inside(rr, hit["_real"]):
                raise Problem("这个 worktree 里有对话正在运行，请先结束对话再删除")

    # 目录已经不在磁盘上：只清这一条记录（prune 会连带清掉没插上的外置盘里的）
    if not os.path.exists(hit["_raw"]):
        res = _run_git(main_root_real, ["worktree", "remove", "--", hit["_raw"]])
        if res.returncode != 0:
            err = (res.stderr.decode("utf-8", "replace").strip().splitlines() or ["清理 worktree 失败"])[-1][:200]
            raise Problem("删除 worktree 失败：" + err)
        _invalidate_cache([main_root_real, hit["_real"]])
        return {"ok": True, "removed": hit["path"], "message": "已清理失效的 worktree 记录，分支和历史对话都保留"}

    args = ["worktree", "remove", *(["--force"] if force else []), "--", hit["_raw"]]
    res = _run_git(main_root_real, args, timeout=TREE_TIMEOUT)
    if res.returncode != 0:
        err_text = res.stderr.decode("utf-8", "replace").strip()
        if not force and ("modified or untracked" in err_text or "contains modified" in err_text or "--force" in err_text):
            cnt = 0
            st_r = _run_git(hit["_real"], ["status", "--porcelain=v2", "-z", "--untracked-files=all"])
            if st_r.returncode == 0:
                cnt = len(_parse_status_v2(st_r.stdout)["files"])
            return {"dirty": True, "files": cnt}
        err = (err_text.splitlines() or ["删除 worktree 失败"])[-1][:200]
        raise Problem("删除 worktree 失败：" + err)

    _invalidate_cache([main_root_real, hit["_real"]])
    return {
        "ok": True,
        "removed": hit["path"],
        "message": "已删除 worktree 目录，分支和历史对话都保留",
    }


def worktree(raw_dir, action, branch="", path="", force=False, running_dirs_fn=None):
    """POST /api/worktree：同一仓库串行执行 add / remove。"""
    if action not in ("add", "remove"):
        raise Problem("请求无效")
    real_dir = _validate_dir(raw_dir)
    root_real = _toplevel(real_dir)
    if not root_real:
        raise Problem("这个文件夹不在 Git 仓库里")
    trees = _parse_worktrees(root_real)
    if not trees:
        raise Problem("无法读取仓库的 worktree 列表")
    main_root_real = trees[0]["_real"]

    with _repo_lock(main_root_real):
        # 进锁后重读一次最新的 worktree 列表
        trees = _parse_worktrees(root_real)
        if not trees:
            raise Problem("无法读取仓库的 worktree 列表")
        main_root_real = trees[0]["_real"]
        if action == "add":
            return _worktree_add(root_real, main_root_real, trees, branch)
        return _worktree_remove(main_root_real, trees, path, bool(force), running_dirs_fn)


# ---------- 不跑 git 的纯文件归属探测（供 /api/list 归组用） ----------

def _read_head_branch(head_path):
    try:
        with open(head_path, "r", encoding="utf-8", errors="replace") as f:
            line = f.readline().strip()
    except OSError:
        return ""
    if line.startswith("ref: refs/heads/"):
        return line[len("ref: refs/heads/"):]
    if line.startswith("ref: "):
        return line[len("ref: "):]
    if len(line) >= 7 and all(c in "0123456789abcdefABCDEF" for c in line[:7]):
        return line[:7]
    return ""


def _stat_mtime(p):
    try:
        st = os.stat(p)
        return (st.st_mtime_ns, st.st_ino, st.st_size)
    except OSError:
        return None


def _probe_git_dir(real_dir):
    """向上查找 .git 目录或文件，不启动 git，算出 (wt_root, main_root, git_path, head_path)。"""
    cur = real_dir
    for _ in range(32):
        git_p = os.path.join(cur, ".git")
        if os.path.isdir(git_p):
            head_p = os.path.join(git_p, "HEAD")
            return cur, cur, git_p, head_p
        if os.path.isfile(git_p):
            try:
                with open(git_p, "r", encoding="utf-8", errors="replace") as f:
                    line = f.readline().strip()
            except OSError:
                return None
            if not line.startswith("gitdir:"):
                return None
            gd = line[len("gitdir:"):].strip()
            if not gd:
                return None
            if not os.path.isabs(gd):
                gd = os.path.normpath(os.path.join(cur, gd))
            gd_real = os.path.realpath(gd)
            head_p = os.path.join(gd_real, "HEAD")
            common_p = os.path.join(gd_real, "commondir")
            main_root = cur
            if os.path.isfile(common_p):
                try:
                    with open(common_p, "r", encoding="utf-8", errors="replace") as f:
                        rel_c = f.readline().strip()
                    if rel_c:
                        common_git = os.path.realpath(os.path.join(gd_real, rel_c))
                        if os.path.basename(common_git) == ".git":
                            main_root = os.path.dirname(common_git)
                except OSError:
                    pass
            return cur, main_root, git_p, head_p
        parent = os.path.dirname(cur)
        if parent == cur or not _allowed_real(parent):
            break
        cur = parent
    return None


def repo_info(raw_dir):
    """不跑 git，读取 .git 判断目录归属，按 mtime 缓存。非仓库或不存在返回 None。"""
    if not isinstance(raw_dir, str) or not raw_dir or "\0" in raw_dir:
        return None
    try:
        full_p = disk.full(raw_dir)
    except disk.Problem:
        return None
    if not os.path.isdir(full_p):
        return None
    real_dir = os.path.realpath(full_p)
    if not _allowed_real(real_dir):
        return None

    dir_mt = _stat_mtime(real_dir)
    with _meta_lock:
        hit = _meta_cache.get(real_dir)
    if hit and hit["dir_mtime"] == dir_mt:
        if hit["info"] is None:
            return None
        if _stat_mtime(hit["git_path"]) == hit["git_mtime"] and _stat_mtime(hit["head_path"]) == hit["head_mtime"]:
            return hit["info"]

    found = _probe_git_dir(real_dir)
    if not found:
        with _meta_lock:
            if len(_meta_cache) > 512:
                _meta_cache.clear()
            _meta_cache[real_dir] = {"dir_mtime": dir_mt, "git_path": "", "git_mtime": None, "head_path": "", "head_mtime": None, "info": None}
        return None

    wt_root, main_root, git_p, head_p = found
    branch = _read_head_branch(head_p)
    info = {
        "root": disk.short(wt_root),
        "main": disk.short(main_root),
        "branch": branch,
        "is_wt": (not osapi.win_eq(wt_root, main_root)) if WIN else (wt_root != main_root),
        "main_missing": not os.path.isdir(main_root),
    }
    with _meta_lock:
        if len(_meta_cache) > 512:
            _meta_cache.clear()
        _meta_cache[real_dir] = {
            "dir_mtime": dir_mt,
            "git_path": git_p,
            "git_mtime": _stat_mtime(git_p),
            "head_path": head_p,
            "head_mtime": _stat_mtime(head_p),
            "info": info,
        }
    return info


def repos_of(dirs):
    """批量计算目录的仓库归属映射（纯文件读取，绝不启动 git），给 /api/list 使用。"""
    out = {}
    seen = set()
    for d in dirs:
        if not isinstance(d, str) or not d or d in seen:
            continue
        seen.add(d)
        info = repo_info(d)
        if info:
            out[d] = info
            if info.get("is_wt") and info.get("main") and info["main"] not in out and not info.get("main_missing"):
                main_info = repo_info(info["main"])
                if main_info:
                    out[info["main"]] = main_info
    return out
