"""Zero-dependency ISO/IEC 18004 QR Code (Versions 1-6, Level L) SVG renderer."""

# (version, size, total_codewords, ec_codewords_per_block, num_blocks, alignment_centers)
_QR_VERSIONS = [
    (1, 21, 26, 7, 1, ()),
    (2, 25, 44, 10, 1, (6, 18)),
    (3, 29, 70, 15, 1, (6, 22)),
    (4, 33, 100, 20, 1, (6, 26)),
    (5, 37, 134, 26, 1, (6, 30)),
    (6, 41, 172, 18, 2, (6, 34)),
]

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(ec_len: int) -> list[int]:
    gen = [1]
    for i in range(ec_len):
        nxt = [0] * (len(gen) + 1)
        root = _EXP[i]
        for j, coef in enumerate(gen):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        gen = nxt
    return gen


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def compute_format_bits(ec_indicator: int, mask_id: int) -> int:
    """Compute 15-bit BCH(15,5) masked format info per ISO/IEC 18004 Annex C."""
    data5 = ((ec_indicator & 0b11) << 3) | (mask_id & 0b111)
    rem = data5 << 10
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= 0x537 << (bit - 10)
    return ((data5 << 10) | rem) ^ 0x5412


def build_qr_matrix(text: str) -> list[list[int]]:
    raw = text.encode("utf-8")
    chosen = None
    for spec in _QR_VERSIONS:
        _, _, total_cw, ec_cw, blocks, _ = spec
        data_cw = total_cw - ec_cw * blocks
        if len(raw) + 2 <= data_cw:
            chosen = (spec, data_cw)
            break
    if chosen is None:
        raise ValueError("QR payload exceeds Version 6-L capacity (134 bytes).")

    (_, size, _, ec_cw, blocks, align), data_cw = chosen

    # Encode byte-mode bit stream: 0100 + 8-bit length + payload + terminator + pad bytes
    bits: list[int] = [0, 1, 0, 0]
    for shift in range(7, -1, -1):
        bits.append((len(raw) >> shift) & 1)
    for byte in raw:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)

    max_bits = data_cw * 8
    bits.extend([0] * min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for idx in range(0, len(bits), 8):
        val = 0
        for b in bits[idx : idx + 8]:
            val = (val << 1) | b
        data_bytes.append(val)

    pad_seq = (0xEC, 0x11)
    while len(data_bytes) < data_cw:
        data_bytes.append(pad_seq[len(data_bytes) % 2])

    # Block splitting & Reed-Solomon interleaving
    block_len = data_cw // blocks
    data_blocks = [data_bytes[i * block_len : (i + 1) * block_len] for i in range(blocks)]
    ec_blocks = [_rs_encode(blk, ec_cw) for blk in data_blocks]

    all_codewords: list[int] = []
    for col_idx in range(block_len):
        for blk in data_blocks:
            all_codewords.append(blk[col_idx])
    for col_idx in range(ec_cw):
        for eblk in ec_blocks:
            all_codewords.append(eblk[col_idx])

    grid = [[0] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            is_func[r][c] = True

    # Finder patterns + white separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = 1 if max(abs(dr - 3), abs(dc - 3)) != 2 else 0
                    set_func(fr + dr, fc + dc, dark)
                else:
                    set_func(fr + dr, fc + dc, 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if (ar < 9 and ac < 9) or (ar < 9 and ac >= size - 8) or (ar >= size - 8 and ac < 9):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = 1 if max(abs(dr), abs(dc)) != 1 else 0
                    set_func(ar + dr, ac + dc, dark)

    # Timing lines
    for i in range(8, size - 8):
        if not is_func[6][i]:
            set_func(6, i, 1 if i % 2 == 0 else 0)
        if not is_func[i][6]:
            set_func(i, 6, 1 if i % 2 == 0 else 0)

    # Reserve format areas & dark module
    for c in [0, 1, 2, 3, 4, 5, 7, 8]:
        set_func(8, c, 0)
    for r in [7, 5, 4, 3, 2, 1, 0]:
        set_func(r, 8, 0)
    for r in range(size - 7, size):
        set_func(r, 8, 0)
    for c in range(size - 8, size):
        set_func(8, c, 0)
    set_func(size - 8, 8, 1)

    # Zig-zag data placement
    total_bits = len(all_codewords) * 8
    bit_pos = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        row_iter = range(size - 1, -1, -1) if upward else range(size)
        for r in row_iter:
            for dc in (0, 1):
                c = col - dc
                if not is_func[r][c]:
                    bit = ((all_codewords[bit_pos >> 3] >> (7 - (bit_pos & 7))) & 1) if bit_pos < total_bits else 0
                    grid[r][c] = bit
                    bit_pos += 1
        upward = not upward
        col -= 2

    # Apply Mask 0: (r + c) % 2 == 0
    for r in range(size):
        for c in range(size):
            if not is_func[r][c] and (r + c) % 2 == 0:
                grid[r][c] ^= 1

    # Write Format Info for Level L (0b01) + Mask 0 (0)
    fmt = compute_format_bits(0b01, 0)
    tl_coords = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for idx, (r, c) in enumerate(tl_coords):
        grid[r][c] = (fmt >> (14 - idx)) & 1

    for idx in range(7):
        grid[size - 1 - idx][8] = (fmt >> (14 - idx)) & 1
    for idx in range(8):
        grid[8][size - 8 + idx] = (fmt >> (7 - idx)) & 1

    return grid


def render_qr_svg(text: str, border: int = 3) -> str:
    matrix = build_qr_matrix(text)
    size = len(matrix)
    dim = size + border * 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" shape-rendering="crispEdges">',
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>',
    ]
    rects = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                rects.append(f"M{c + border},{r + border}h1v1h-1z")
    parts.append(f'<path d="{"".join(rects)}" fill="#0f172a"/>')
    parts.append("</svg>")
    return "".join(parts)
