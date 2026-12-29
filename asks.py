"""从终端画面里认出“它在等你选”的那一段：要做什么、为什么问、有哪些选项。认不准就返回 None，让人到终端里处理。"""
import hashlib, json, re

FOOT = re.compile(r"\besc to (?:cancel|go back)\b|\benter to (?:confirm|select|submit)\b|\benter Confirm\b|\benter continue\b|\btab to amend\b", re.I)
RULE = re.compile(r"\s*─{20,}\s*$")
DASH = re.compile(r"\s*╌{20,}\s*$")
NUM = re.compile(r"(\s*(?:[❯›>]\s+)?)(\d+)\.\s+(\S.*)$")
AT = re.compile(r"\s*([❯›>])\s+(\S.*)$")
PLAIN = re.compile(r"(?:Yes|No|Allow|Deny|Trust|Don't trust)\b")
MORE = re.compile(r"\s*[↑↓]\s*(\d+) more lines?\s*$")
ASKS = re.compile(r"\s*(?:Would you like|Do you want|Allow|Do you trust|Trust this)\b.*\?")
LEFT = re.compile(r"\s*(?:⚠\ufe0f?\s*)?Claude Code will automatically block this request in (\d+:\d\d|\d+\s*\w+)(?:, to avoid holding up an unattended session)?\.?")
WRITE = re.compile(r"(?:Type something|Tell Claude what|Chat about)", re.I)  # 选了之后还要打字的


def indent(s):
    return len(s) - len(s.lstrip())


def bare(s):
    return re.sub(r"^\s*│ ?", "", s).rstrip()


def block(lines):
    """去掉前后空行和公共缩进。"""
    lines = [bare(x) for x in lines]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    cut = min((indent(x) for x in lines if x), default=0)
    return "\n".join(x[cut:] for x in lines)


def flat(s):
    return re.sub(r"\s+", "", s)


def choices(lines, foot):
    """返回 (第一个选项在第几行, 选项, 光标停在第几个)。"""
    here = next((i for i in range(foot - 1, -1, -1) if AT.match(lines[i])), None)
    if here is None:
        return None
    if not NUM.match(lines[here]):  # 没有编号的，只认“是 / 否”这一类，免得把别的内容当成选项
        col = lines[here].index(AT.match(lines[here])[2])
        same = lambda s: s[:col].strip(" ❯›>") == "" and s[col:col + 1].strip() and PLAIN.match(s[col:])
        a = b = here
        while a > 0 and same(lines[a - 1]):
            a -= 1
        while b + 1 < foot and same(lines[b + 1]):
            b += 1
        out = [{"label": lines[i][col:].strip(), "note": ""} for i in range(a, b + 1)]
        return (a, out, here - a, b) if same(lines[here]) and len(out) > 1 else None
    first = here
    while NUM.match(lines[first]) is None or int(NUM.match(lines[first])[2]) != 1:
        first -= 1
        if first < 0 or RULE.match(lines[first]) or not lines[first].strip():
            return None
    out, on, col, last = [], 0, len(NUM.match(lines[first])[1]), first
    for i in range(first, foot):
        s = lines[i]
        m = NUM.match(s)
        if m and len(m[1]) == col and int(m[2]) == len(out) + 1:
            if i == here:
                on = len(out)
            out.append({"label": m[3].strip(), "note": ""})
        elif not s.strip() or RULE.match(s) or indent(s) <= col:
            break
        else:
            out[-1]["note"] += ("\n" if out[-1]["note"] else "") + s.strip()
        last = i
    return (first, out, on, last) if len(out) > 1 and here <= last else None


def parse(text):
    lines = text.rstrip().splitlines()[-600:]
    tail = [i for i, s in enumerate(lines) if s.strip()][-4:]
    foot = next((i for i in tail if FOOT.search(lines[i])), None)
    if foot is None:
        return None
    got = choices(lines, foot)
    if not got:
        return None
    first, opts, on, last = got
    if sum(1 for s in lines[last + 1:foot] if s.strip()) > 2 or any(re.match(r"\[.?\] ", o["label"]) for o in opts):
        return None  # 能勾好几个的，按键不一样
    more = next((int(MORE.match(s)[1]) for s in lines[first:] if MORE.match(s)), 0)
    top = None if more else next((i for i in range(first - 1, -1, -1) if RULE.match(lines[i])), None)  # 有没显示出来的，开头的横线就不在画面里；再往上是旧内容
    title = note = body = why = ""
    codex = any(re.match(r"\s*›\s+\d+\.", s) for s in lines[first:last + 1])
    if codex:
        at = next((i for i in range(first - 1, max(-1, first - 80), -1) if ASKS.match(lines[i])), None)
        if at is None:
            return None
        ask, more_words = re.match(r"(.*?\?)\s*(.*)", lines[at].strip()).groups()
        parts = [p for p in re.split(r"\n\s*\n", "\n".join(lines[at + 1:first])) if p.strip()]
        if more_words:  # 问句后面同一段里接着解释的话
            glued = parts.pop(0) if parts and lines[at + 1].strip() else ""
            why = " ".join([more_words, *(x.strip() for x in glued.splitlines())])
            above = []
            for x in reversed(lines[:at]):
                if x.strip() == "Folder access":
                    parts.insert(0, "\n".join(reversed(above)))
                    break
                above.append(x)
        keep = []
        for p in parts:
            if re.match(r"\s*Reason:", p):
                why = " ".join(x.strip() for x in p.strip().splitlines())[7:].strip()
            elif not re.match(r"\s*Environment:", p):
                keep.append(p)
        body = re.sub(r"^\$ ", "", block("\n\n".join(keep).splitlines()))
    else:
        room = lines[top + 1 if top is not None else max(0, first - 60):first]
        while room and not room[-1].strip():
            room.pop()
        q = len(room)
        while q and room[q - 1].strip() and not DASH.match(room[q - 1]):
            q -= 1
        ask = " ".join(s.strip() for s in room[q:])
        room = room[:q]
        marks = [i for i, s in enumerate(room) if DASH.match(s)]
        if marks:
            why = " ".join(block(room[marks[-1] + 1:]).split("\n"))
            head = block(room[:marks[0]]).split("\n") if len(marks) > 1 else []
            part = room[marks[0] + 1:marks[-1]] if len(marks) > 1 else room[:marks[0]]
            if more:  # 只要紧挨着的那一段
                part, n = room[:marks[-1]], marks[-1]
                bar = bool(n) and part[-1].lstrip().startswith("│")
                while n and (part[n - 1].lstrip().startswith("│") if bar else part[n - 1].strip() and not DASH.match(part[n - 1]) and not RULE.match(part[n - 1])):
                    n -= 1
                part, head = part[n:], []
            body = block(part)
        else:
            head, body = [], ""
            text = block(room).split("\n")
            head = text[:1]
            body = "\n".join(text[1:]).strip("\n")
        title, note = (head[0].strip() if head else ""), " ".join(x.strip() for x in head[1:] if x.strip())
        if top is None and not more:
            more = -1  # 开头不在画面里，说不准少了多少
        if not re.search(r"[?？]", ask):  # 问句不在最后一段：有的写在标题，有的写在中间
            asked = next((x.strip() for x in [*reversed(body.split("\n")), title] if re.search(r"[?？]$", x.strip())), "")
            if asked:
                why = (why + " " + ask).strip()
                body = "\n".join(x for x in body.split("\n") if x.strip() != asked).strip("\n")
                ask, title = asked, "" if title == asked else title
    if not ask:
        return None
    left = ""  # 倒计时每秒都在变，单独拿出来，不算进指纹，不然点哪一下都会被当成“提问已经变了”
    hit = LEFT.search(why)
    if hit:
        left, why = hit[1], (why[:hit.start()] + why[hit.end():]).strip()
    for o in opts:
        if WRITE.match(o["label"]):
            o["write"] = True
    out = {"title": title, "note": note, "body": body, "why": why, "ask": ask, "more": more, "options": opts}
    out["sig"] = hashlib.md5(json.dumps(out, ensure_ascii=False).encode()).hexdigest()[:16]
    out["on"] = on
    out["left"] = left
    return out


def whole(card, commands):
    """画面上的命令会折行、会放不下；记录里有原文就换成原文。对不上的不换。"""
    seen = flat(card["body"])
    if len(seen) < 3 and not card["more"]:
        return card
    hits = [c for c in dict.fromkeys(commands) if c and (flat(c).endswith(seen) if card["more"] else flat(c) == seen)] if seen else []
    return dict(card, body=hits[0], more=0) if len(hits) == 1 else card


def moves(card, n):
    d = n - card["on"]
    return ("\x1b[B" if d > 0 else "\x1b[A") * abs(d)
