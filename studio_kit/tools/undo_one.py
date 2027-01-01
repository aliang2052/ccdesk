"""只抽掉某一次改动、别的改动原样留下（修改单里的“退回这一条”）。

记 done=这条改完后、was=这条改之前、now=现在：把 done→was 的改动套到 now 上。
和后来的改动碰到同一处就抛 Clash，由调用方换别的办法，绝不猜。
"""
from __future__ import annotations

import difflib
import re

NONE = object()
_TOK = re.compile(r"\d+(?:\.\d+)?|[^\W\d]\w*|\s+|.", re.S)
_HEAD = re.compile(r"(?:async\s+)?(const|let|var|function\*?|class)\s+")


class Clash(Exception):
    pass


def _ops(a: list[str], b: list[str], tail: bool = False):
    """[(a起, a止, b起, b止)]。先去掉相同的头尾（tail：先去尾再去头）；太长的不细比，整段算一处。"""
    i = j = 0
    n = min(len(a), len(b))
    for end in (tail, not tail):
        if end:
            while j < n - i and a[-1 - j] == b[-1 - j]:
                j += 1
        else:
            while i < n - j and a[i] == b[i]:
                i += 1
    x, y = a[i : len(a) - j], b[i : len(b) - j]
    if not x and not y:
        return []
    if not x or not y or len(x) * len(y) > 4_000_000:
        return [(i, i + len(x), i, i + len(y))]
    return [(i + p, i + q, i + r, i + s) for t, p, q, r, s in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes() if t != "equal"]


def _edits(a: str, b: str, tail: bool) -> list[tuple[int, int, str]]:
    """a→b 的改动，写成 a 上的 (起, 止, 换成什么)：先按行，行内再按词。"""
    A, B = a.splitlines(True), b.splitlines(True)
    at = [0]
    for s in A:
        at.append(at[-1] + len(s))
    out = []
    for p, q, r, s in _ops(A, B, tail):
        X, Y = _TOK.findall("".join(A[p:q])), _TOK.findall("".join(B[r:s]))
        pos = [at[p]]
        for t in X:
            pos.append(pos[-1] + len(t))
        out += [(pos[i], pos[j], "".join(Y[k:l])) for i, j, k, l in _ops(X, Y)]
    return out


def _apart(s: str, x: tuple, y: tuple) -> bool:
    """两处改动挨着时：正好在行与行的交界处、各改各的行，才算互不相干。"""
    at = y[0]
    if x[1] != at or x[:2] == y[:2]:
        return False
    above = (at == 0 or s[at - 1] == "\n") and (not x[2] or x[2].endswith("\n"))
    below = (y[1] == at or s[at] == "\n") and (y[2].startswith("\n") or not y[2])
    return above or below


def text(was: str, done: str, now: str) -> str:
    if was == done or now == was:
        return now
    if now == done:
        return was
    was, done, now = was + "\n", done + "\n", now + "\n"      # 末行有没有换行不该影响对齐
    # 加了一段、前后又有相同的行（比如空行）时，对齐方式不止一种，都试过还撞上才算冲突
    for x, y in ((False, False), (True, True), (True, False), (False, True)):
        mine, theirs = _edits(done, was, x), _edits(done, now, y)
        if all(a == b or max(a[0], b[0]) > min(a[1], b[1]) or _apart(done, *sorted((a, b), key=lambda e: e[:2])) for a in mine for b in theirs):
            break
    else:
        raise Clash("改的是同一处")
    out, end = [], len(done)
    for p, q, s in sorted(set(mine) | set(theirs), reverse=True):
        out += [done[q:end], s]
        end = p
    res = "".join([done[:end], *reversed(out)])
    return res[:-1] if res.endswith("\n") else res


def _top_names(s: str) -> set[str]:
    """写在行首（顶层）的声明，包括 const A = …, B = … 里的每一个。"""
    out = set()
    for line in s.splitlines():
        h = _HEAD.match(line)
        if not h:
            continue
        line = re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`", "0", line[h.end():])
        deep, flat = 0, ""
        for c in line:
            deep += c in "([{"
            if not deep:
                flat += c
            deep -= c in ")]}"
        for part in flat.split(",") if h[1] in ("const", "let", "var") else [flat]:
            n = re.match(r"\s*([A-Za-z_$][\w$]*)", part)
            if n:
                out.add(n[1])
    return out


def lost_names(now: str, new: str, everything: str) -> list[str]:
    """被抽掉的声明，剩下的代码里却还在用。"""
    return sorted(n for n in _top_names(now) - _top_names(new) if re.search(rf"(?<![\w$.]){re.escape(n)}(?![\w$])", everything))


def _by_id(v):
    if isinstance(v, list) and all(isinstance(e, dict) and isinstance(e.get("id"), str) for e in v):
        m = {e["id"]: e for e in v}
        if len(m) == len(v):
            return m
    return None


def layer(was, done, now, path=(), hit=None, kept=None, force=False):
    """修改层：现在的值还是这条改完时的值，才改回去；后来又改过的不动，记进 kept。
    force：后来改过的也照 was 写（用来把用户的改动搬到“改之前”那份上）。"""
    if was == done:
        return now
    if all(isinstance(x, dict) for x in (was, done, now)):
        out = {}
        for k in [*now, *(k for k in was if k not in now)]:
            v = layer(was.get(k, NONE), done.get(k, NONE), now.get(k, NONE), (*path, k), hit, kept, force)
            if v is not NONE:
                out[k] = v
        return out
    if now == done:
        if hit is not None:
            hit.append((path, was, now))
        return was
    if now == was:
        return now
    ids = [_by_id(x) for x in (was, done, now)]
    if all(x is not None for x in ids):
        return list(layer(*ids, path, hit, kept, force).values())
    if force:
        return was
    if kept is not None:
        kept.append(path)
    return now
