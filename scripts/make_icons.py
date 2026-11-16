"""一次性脚本：生成 PWA 图标（无第三方依赖，直接拼 PNG）。

画法：深色圆角底 + 强调色 RSS 弧线。掩膜版多留 20% 安全边距，
因为 Android 会按自己的形状裁切。
"""

import struct
import zlib
from pathlib import Path

BG = (15, 17, 21)
FG = (74, 158, 255)

OUT = Path(__file__).parent.parent / "frontend" / "public"


def rounded_alpha(x: int, y: int, size: int, radius: float) -> bool:
    """圆角矩形内判定。"""
    cx = min(max(x, radius), size - radius)
    cy = min(max(y, radius), size - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius**2


def draw(size: int, *, maskable: bool) -> list[list[tuple[int, int, int, int]]]:
    rows: list[list[tuple[int, int, int, int]]] = []
    # 掩膜版内容缩到 60%，保证落在 80% 安全区内
    scale = 0.6 if maskable else 1.0
    radius = size * 0.22
    body = size * scale
    offset = (size - body) / 2

    # RSS 图形：左下角圆点 + 两条 1/4 圆弧
    dot_x = offset + body * 0.28
    dot_y = offset + body * 0.72
    dot_r = body * 0.085
    arc_center = (dot_x, dot_y)
    stroke = body * 0.085

    for y in range(size):
        row: list[tuple[int, int, int, int]] = []
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            inside = rounded_alpha(px, py, size, radius) if not maskable else True
            if not inside:
                row.append((0, 0, 0, 0))
                continue

            color = BG
            dist = ((px - arc_center[0]) ** 2 + (py - arc_center[1]) ** 2) ** 0.5
            dx, dy = px - arc_center[0], py - arc_center[1]
            upper_right = dx >= 0 and dy <= 0
            if dist <= dot_r:
                color = FG
            elif upper_right and abs(dist - body * 0.30) <= stroke / 2:
                color = FG
            elif upper_right and abs(dist - body * 0.52) <= stroke / 2:
                color = FG
            row.append((*color, 255))
        rows.append(row)
    return rows


def write_png(path: Path, rows: list[list[tuple[int, int, int, int]]]) -> None:
    height = len(rows)
    width = len(rows[0])

    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter type: none
        for r, g, b, a in row:
            raw += bytes((r, g, b, a))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)
    print(f"{path.name}: {width}x{height}, {len(png)} bytes")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    write_png(OUT / "icon-192.png", draw(192, maskable=False))
    write_png(OUT / "icon-512.png", draw(512, maskable=False))
    write_png(OUT / "icon-maskable-512.png", draw(512, maskable=True))


if __name__ == "__main__":
    main()
