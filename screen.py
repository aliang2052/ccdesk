"""把终端输出还原成屏幕上看到的文字。只管字和位置，不管颜色；够用来读状态行。"""
import re, unicodedata

SEQ = re.compile(r"\x1b(?:\[([<=>?]?)([0-9;:]*)([ -/]*)([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|[P_^X][^\x1b]*\x1b\\|[()*+#%][ -~]|([ -~]))|([\x00-\x1f\x7f])|([^\x00-\x1f\x7f]+)")
PART = re.compile(r"\x1b(?:\[[0-9;:<=>? -/]*|\][^\x07\x1b]*\x1b?|[P_^X][^\x1b]*\x1b?|[()*+#%])?$")


def width(c):
    if c < "\u0300":
        return 1
    if unicodedata.combining(c) or c in "\u200b\u200d\ufe0e\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


class Screen:
    def __init__(self, cols, rows):
        self.cols, self.rows, self.rest, self.other = cols, rows, "", None
        self.wipe()

    def wipe(self):
        self.g, self.x, self.y, self.kept = [self.blank() for _ in range(self.rows)], 0, 0, (0, 0)
        self.top, self.end = 0, self.rows - 1

    def blank(self):
        return [" "] * self.cols

    def resize(self, cols, rows):
        g = [(r + [" "] * cols)[:cols] for r in self.g]
        drop = max(0, self.y - rows + 1)  # 变矮时保住光标所在的行
        g = g[drop:][:rows]
        self.cols, self.rows, self.other = cols, rows, None
        self.g = g + [self.blank() for _ in range(rows - len(g))]
        self.x, self.y, self.top, self.end = min(self.x, cols - 1), min(self.y - drop, rows - 1), 0, rows - 1

    def up(self, n=1):
        for _ in range(min(n, self.rows)):
            del self.g[self.top]
            self.g.insert(self.end, self.blank())

    def down(self, n=1):
        for _ in range(min(n, self.rows)):
            del self.g[self.end]
            self.g.insert(self.top, self.blank())

    def newline(self):
        if self.y == self.end:
            self.up()
        elif self.y < self.rows - 1:
            self.y += 1

    def put(self, text):
        for c in text:
            w = width(c)
            if not w:
                continue
            if self.x + w > self.cols:
                self.x = 0
                self.newline()
            row = self.g[self.y]
            row[self.x] = c
            if w == 2:
                row[self.x + 1] = ""
            self.x += w

    def feed(self, text):
        text = self.rest + text
        cut = PART.search(text)  # 一个控制序列可能分两次到
        self.rest = text[cut.start():] if cut and len(text) - cut.start() < 4000 else ""
        for m in SEQ.finditer(text[:len(text) - len(self.rest)]):
            if m[7]:
                self.put(m[7])
            elif m[6]:
                self.control(m[6])
            elif m[4]:
                if not m[3]:
                    self.csi(m[1], m[2], m[4])
            elif m[5]:
                self.esc(m[5])

    def control(self, c):
        if c == "\r":
            self.x = 0
        elif c in "\n\x0b\x0c":
            self.newline()
        elif c == "\b":
            self.x = max(0, self.x - 1)
        elif c == "\t":
            self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)

    def esc(self, c):
        if c == "7":
            self.kept = (self.x, self.y)
        elif c == "8":
            self.x, self.y = min(self.kept[0], self.cols - 1), min(self.kept[1], self.rows - 1)
        elif c == "M":
            if self.y == self.top:
                self.down()
            else:
                self.y = max(0, self.y - 1)
        elif c in "DE":
            self.newline()
            if c == "E":
                self.x = 0
        elif c == "c":
            self.wipe()

    def csi(self, mark, args, c):
        p = [int(x.split(":")[0] or 0) if x else 0 for x in args.split(";")]
        n, row = max(1, p[0]), self.g[self.y]
        self.x = min(self.x, self.cols - 1) if c not in "m" else self.x
        if mark:
            if mark == "?" and c in "hl" and p[0] in (47, 1047, 1049):  # 切到另一块屏幕，回来时还原
                if c == "h" and not self.other:
                    keep = (self.g, self.x, self.y)
                    self.wipe()
                    self.other = keep
                elif c == "l" and self.other:
                    self.g, self.x, self.y = self.other
                    self.other = None
            return
        if c in "Hf":
            self.y, self.x = min(n, self.rows) - 1, min(max(1, p[1] if len(p) > 1 else 1), self.cols) - 1
        elif c == "A":
            self.y = max(0, self.y - n)
        elif c in "Be":
            self.y = min(self.rows - 1, self.y + n)
        elif c in "Ca":
            self.x = min(self.cols - 1, self.x + n)
        elif c == "D":
            self.x = max(0, self.x - n)
        elif c in "EF":
            self.x, self.y = 0, min(self.rows - 1, self.y + n) if c == "E" else max(0, self.y - n)
        elif c in "G`":
            self.x = min(n, self.cols) - 1
        elif c == "d":
            self.y = min(n, self.rows) - 1
        elif c == "K":
            a, b = {0: (self.x, self.cols), 1: (0, self.x + 1), 2: (0, self.cols)}.get(p[0], (0, 0))
            row[a:b] = [" "] * (b - a)
        elif c == "J":
            if p[0] == 0:
                row[self.x:] = [" "] * (self.cols - self.x)
                self.g[self.y + 1:] = [self.blank() for _ in range(self.rows - self.y - 1)]
            elif p[0] == 1:
                row[:self.x + 1] = [" "] * (self.x + 1)
                self.g[:self.y] = [self.blank() for _ in range(self.y)]
            elif p[0] == 2:
                self.g = [self.blank() for _ in range(self.rows)]
        elif c == "X":
            b = min(self.cols, self.x + n)
            row[self.x:b] = [" "] * (b - self.x)
        elif c == "P":
            del row[self.x:self.x + n]
            row.extend([" "] * (self.cols - len(row)))
        elif c == "@":
            row[self.x:self.x] = [" "] * min(n, self.cols - self.x)
            del row[self.cols:]
        elif c in "LM" and self.top <= self.y <= self.end:
            for _ in range(min(n, self.end - self.y + 1)):
                if c == "L":
                    del self.g[self.end]
                    self.g.insert(self.y, self.blank())
                else:
                    del self.g[self.y]
                    self.g.insert(self.end, self.blank())
        elif c == "S":
            self.up(n)
        elif c == "T":
            self.down(n)
        elif c == "r":
            self.top, self.end = n - 1, min(p[1] if len(p) > 1 and p[1] else self.rows, self.rows) - 1
            self.x = self.y = 0
        elif c == "s":
            self.kept = (self.x, self.y)
        elif c == "u":
            self.esc("8")

    def text(self):
        return "\n".join("".join(r).rstrip() for r in self.g)
