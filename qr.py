"""纯标准库二维码编码器：字节模式、纠错等级 M、版本 1–26 自动选择、8 种掩码完整评分。"""

# 版本 1–26 纠错等级 M 参数：(总数据码字, 每块纠错码字, 第一组块数, 第一组数据码字, 第二组块数, 第二组数据码字)
_VERSIONS = (
    None,
    (16, 10, 1, 16, 0, 0),   # V1  (21x21)
    (28, 16, 1, 28, 0, 0),   # V2  (25x25)
    (44, 26, 1, 44, 0, 0),   # V3  (29x29)
    (64, 18, 2, 32, 0, 0),   # V4  (33x33)
    (86, 24, 2, 43, 0, 0),   # V5  (37x37)
    (108, 16, 4, 27, 0, 0),  # V6  (41x41)
    (124, 18, 4, 31, 0, 0),  # V7  (45x45)
    (154, 22, 2, 38, 2, 39), # V8  (49x49)
    (182, 22, 3, 36, 2, 37), # V9  (53x53)
    (216, 26, 4, 43, 1, 44), # V10 (57x57)
    (254, 30, 1, 50, 4, 51),  # V11
    (290, 22, 6, 36, 2, 37),  # V12
    (334, 22, 8, 37, 1, 38),  # V13
    (365, 24, 4, 40, 5, 41),  # V14
    (415, 24, 5, 41, 5, 42),  # V15
    (453, 28, 7, 45, 3, 46),  # V16
    (507, 28, 10, 46, 1, 47),  # V17
    (563, 26, 9, 43, 4, 44),  # V18
    (627, 26, 3, 44, 11, 45),  # V19
    (669, 26, 3, 41, 13, 42),  # V20
    (714, 26, 17, 42, 0, 0),  # V21
    (782, 28, 17, 46, 0, 0),  # V22
    (860, 28, 4, 47, 14, 48),  # V23
    (914, 28, 6, 45, 14, 46),  # V24
    (1000, 28, 8, 47, 13, 48),  # V25
    (1062, 28, 19, 46, 4, 47),  # V26
)

_ALIGN = (
    (),
    (),
    (6, 18),
    (6, 22),
    (6, 26),
    (6, 30),
    (6, 34),
    (6, 22, 38),
    (6, 24, 42),
    (6, 26, 46),
    (6, 28, 50),
    (6, 30, 54),
    (6, 32, 58),
    (6, 34, 62),
    (6, 26, 46, 66),
    (6, 26, 48, 70),
    (6, 26, 50, 74),
    (6, 30, 54, 78),
    (6, 30, 56, 82),
    (6, 30, 58, 86),
    (6, 34, 62, 90),
    (6, 28, 50, 72, 94),
    (6, 26, 50, 74, 98),
    (6, 30, 54, 78, 102),
    (6, 28, 54, 80, 106),
    (6, 32, 58, 84, 110),
    (6, 30, 58, 86, 114),
)

_EXP = [0] * 512
_LOG = [0] * 256


def _init_gf():
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_gf()


def _gf_mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_gen(n):
    poly = [1]
    for i in range(n):
        nxt = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        poly = nxt
    return poly


def _rs_ec(data, ec_len):
    gen = _rs_gen(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


def _pick_version(nbytes):
    for ver in range(1, len(_VERSIONS)):
        data_cw = _VERSIONS[ver][0]
        len_bits = 8 if ver <= 9 else 16
        if 4 + len_bits + nbytes * 8 <= data_cw * 8:
            return ver
    raise ValueError(f"内容过长（{nbytes} 字节），超过二维码版本 26 容量")


def _encode_data(raw, ver):
    data_cw = _VERSIONS[ver][0]
    bits = []

    def push(val, width):
        for i in range(width - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)
    push(len(raw), 8 if ver <= 9 else 16)
    for b in raw:
        push(b, 8)
    cap = data_cw * 8
    term = min(4, cap - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8:
        bits.append(0)
    out = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        out.append(v)
    pad = (0xEC, 0x11)
    idx = 0
    while len(out) < data_cw:
        out.append(pad[idx & 1])
        idx += 1
    return out


def _interleave(data_codewords, ver):
    _, ec_len, g1_n, g1_d, g2_n, g2_d = _VERSIONS[ver]
    blocks = []
    pos = 0
    for count, size in ((g1_n, g1_d), (g2_n, g2_d)):
        for _ in range(count):
            blk = data_codewords[pos:pos + size]
            pos += size
            blocks.append((blk, _rs_ec(blk, ec_len)))
    out = []
    max_d = max(len(b[0]) for b in blocks)
    for i in range(max_d):
        for d, _ in blocks:
            if i < len(d):
                out.append(d[i])
    for i in range(ec_len):
        for _, e in blocks:
            out.append(e[i])
    return out


def _bch(val, poly, shift):
    rem = val << shift
    top = 1 << (poly.bit_length() - 1)
    for i in range(rem.bit_length() - 1, shift - 1, -1):
        if rem & (1 << i):
            rem ^= poly << (i - (poly.bit_length() - 1))
    return (val << shift) | rem


def _format_bits(mask):
    # 纠错等级 M 对应两位 00
    return _bch(mask, 0x537, 10) ^ 0x5412


def _version_bits(ver):
    return _bch(ver, 0x1F25, 12)


def _base_matrix(ver):
    size = ver * 4 + 17
    mat = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def put(r, c, v):
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = 1 if v else 0
            func[r][c] = True

    # 三个定位图案 + 1 格白边
    for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    put(r, c, in_outer and (on_border or in_core))

    # 时序图案
    for i in range(8, size - 8):
        put(6, i, (i & 1) == 0)
        put(i, 6, (i & 1) == 0)

    # 对齐图案
    pts = _ALIGN[ver]
    for r0 in pts:
        for c0 in pts:
            # 从版本 7 起，部分对齐图案覆盖时序线。
            if (r0, c0) in ((6, 6), (6, size - 7), (size - 7, 6)):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    put(r0 + dr, c0 + dc, max(abs(dr), abs(dc)) != 1)

    # 预留格式信息区 + 固定黑点
    for i in range(9):
        if not func[8][i]:
            put(8, i, 0)
        if not func[i][8]:
            put(i, 8, 0)
    for i in range(size - 8, size):
        put(8, i, 0)
    for i in range(size - 7, size):
        put(i, 8, 0)
    put(size - 8, 8, 1)

    # 版本 >= 7 写入版本信息
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            bit = (vbits >> i) & 1
            a, b = divmod(i, 3)
            put(size - 11 + b, a, bit)
            put(a, size - 11 + b, bit)

    return mat, func


def _place_bits(mat, func, codewords):
    size = len(mat)
    bits = []
    for cw in codewords:
        for i in range(7, -1, -1):
            bits.append((cw >> i) & 1)
    idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not func[r][c]:
                    mat[r][c] = bits[idx] if idx < len(bits) else 0
                    idx += 1
        up = not up
        col -= 2


def _write_format(mat, mask):
    size = len(mat)
    fb = _format_bits(mask)
    # 副本 1：左上角周围
    for i, c in enumerate((0, 1, 2, 3, 4, 5, 7, 8)):
        mat[8][c] = (fb >> (14 - i)) & 1
    for i, r in enumerate((7, 5, 4, 3, 2, 1, 0)):
        mat[r][8] = (fb >> (6 - i)) & 1
    # 副本 2：左下与右上
    for i in range(7):
        mat[size - 1 - i][8] = (fb >> (14 - i)) & 1
    for i in range(8):
        mat[8][size - 8 + i] = (fb >> (7 - i)) & 1


_MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
)

_FINDER_A = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
_FINDER_B = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)


def _penalty(mat):
    n = len(mat)
    score = 0
    # 规则 1：同色连续 >= 5
    for r in range(n):
        row = mat[r]
        run = 1
        for c in range(1, n):
            if row[c] == row[c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(n):
        run = 1
        for r in range(1, n):
            if mat[r][c] == mat[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # 规则 2：2x2 同色块
    for r in range(n - 1):
        r0, r1 = mat[r], mat[r + 1]
        for c in range(n - 1):
            v = r0[c]
            if v == r0[c + 1] == r1[c] == r1[c + 1]:
                score += 3
    # 规则 3：类似定位符的 1:1:3:1:1 比例带 4 格白边
    for r in range(n):
        row = mat[r]
        for c in range(n - 10):
            seg = tuple(row[c:c + 11])
            if seg == _FINDER_A or seg == _FINDER_B:
                score += 40
    for c in range(n):
        col = [mat[r][c] for r in range(n)]
        for r in range(n - 10):
            seg = tuple(col[r:r + 11])
            if seg == _FINDER_A or seg == _FINDER_B:
                score += 40
    # 规则 4：黑点占比偏离 50%
    dark = sum(sum(row) for row in mat)
    total = n * n
    score += (abs(2 * dark - total) * 10 // total) * 10
    return score


def encode(text):
    """将字符串编码为二维码矩阵，返回由 '0'/'1' 组成的字符串列表。"""
    raw = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    ver = _pick_version(len(raw))
    cw = _interleave(_encode_data(raw, ver), ver)
    base, func = _base_matrix(ver)
    _place_bits(base, func, cw)
    size = len(base)
    best_mat = None
    best_score = None
    for mask_id, fn in enumerate(_MASKS):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and fn(r, c):
                    cand[r][c] ^= 1
        _write_format(cand, mask_id)
        sc = _penalty(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_mat = cand
    return ["".join("1" if v else "0" for v in row) for row in best_mat]
