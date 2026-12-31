"""从 Git 提交发布到本机运行目录。校验旧文件后才写入，保留用户数据和其他工作区。"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


def commit(ref):
    return git("rev-parse", "--verify", ref + "^{commit}").decode().strip()


def files(ref):
    names = git("ls-tree", "--name-only", ref).decode().splitlines()
    return {name: git("show", ref + ":" + name) for name in names
            if name.endswith(".py") or name in ("index.html", "start.sh", "VERSION", "CHANGELOG.md")}


def put(path, data):
    if data is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.chmod(0o755 if path.name == "start.sh" else 0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def deploy(root, baseline, target, dry_run=False):
    online = commit("refs/heads/online")
    before, after = files(commit(baseline)), files(commit(target))
    if not {"VERSION", "CHANGELOG.md", "index.html", "server.py"} <= after.keys():
        raise SystemExit("目标版本缺少运行文件")
    version = after["VERSION"].decode().strip()
    if not after["CHANGELOG.md"].decode().split("## ", 1)[-1].startswith("v" + version + " "):
        raise SystemExit("版本号与更新日志不一致")
    names = set(before) | set(after) | {p.name for p in root.glob("*.py")}

    def check(name):
        path = root / name
        if (path.is_symlink() or name not in before and name not in after
                or (path.read_bytes() if path.exists() else None) != before.get(name)):
            raise SystemExit(f"运行目录有未归档的改动，已停止发布：{name}")

    for name in names:
        check(name)
    changed = sorted((n for n in names if before.get(n) != after.get(n)),
                     key=lambda n: (n in ("index.html", "VERSION"), n == "VERSION", n))
    print(f"{root}  v{version}，变动 {len(changed)} 个文件")
    if dry_run:
        return
    done = []
    try:
        for name in changed:
            check(name)
            put(root / name, after.get(name))
            done.append(name)
        git("update-ref", "-m", "CCDesk v" + version, "refs/heads/online", commit(target), online)
    except BaseException:
        for name in reversed(done):
            put(root / name, before.get(name))
        raise
    print("文件发布完成，重启后台后生效")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("target", nargs="?", default="HEAD")
    cli.add_argument("--baseline", default="online")
    cli.add_argument("--dry-run", action="store_true")
    args = cli.parse_args()
    root = Path(git("rev-parse", "--git-common-dir").decode().strip()).resolve().parent.parent
    if not (root / "server.py").is_file():
        cli.error("未找到运行目录")
    deploy(root, args.baseline, commit(args.target), args.dry_run)
