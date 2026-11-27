#!/usr/bin/env python3
"""Make an Xcursor theme whose arrow is a stock theme's arrow scaled up.

Stock cursor themes stop around 96 pixels; a partially sighted player wants
more. This takes the largest image in one Xcursor file (Adwaita's left_ptr by
default), scales it by nearest neighbour so the edges stay crisp, and writes a
theme directory with one cursor file holding every requested size plus the
aliases X clients ask for. Point XCURSOR_PATH at the parent directory and set
XCURSOR_THEME and XCURSOR_SIZE; tools/openenroth/run.sh does that for the game
container, which must carry libxcursor1 or every setting is ignored.

    tools/openenroth/make-cursor-theme.py                # Blazon-Big under CURSOR_THEME_DIR
    tools/openenroth/make-cursor-theme.py --scales 1.5 2 # only 144 and 192 from a 96 source
"""
import argparse
import os
import struct
import sys

from mm7_config import load_settings

IMAGE_CHUNK = 0xFFFD0002
ALIASES = (
    "default", "arrow", "top_left_arrow", "pointer", "hand2", "hand1", "xterm",
    "watch", "left_ptr_watch", "question_arrow", "crosshair", "fleur",
    "sb_h_double_arrow", "sb_v_double_arrow", "X_cursor",
)


def largest_image(path):
    """Return (nominal size, width, height, xhot, yhot, pixels) of the biggest image in an Xcursor file."""
    data = open(path, "rb").read()
    if data[:4] != b"Xcur":
        sys.exit(f"{path} is not an Xcursor file")
    count = struct.unpack("<I", data[12:16])[0]
    best = None
    for index in range(count):
        kind, nominal, position = struct.unpack("<III", data[16 + 12 * index:28 + 12 * index])
        if kind == IMAGE_CHUNK and (best is None or nominal > best[0]):
            best = (nominal, position)
    if best is None:
        sys.exit(f"{path} holds no cursor images")
    nominal, position = best
    _, _, _, _, width, height, xhot, yhot, _ = struct.unpack("<9I", data[position:position + 36])
    pixels = struct.unpack(f"<{width * height}I", data[position + 36:position + 36 + 4 * width * height])
    return nominal, width, height, xhot, yhot, pixels


def scaled_chunk(source, scale):
    """Nearest-neighbour resample by any positive factor, so 1.5 gives 144 from 96."""
    nominal, width, height, xhot, yhot, pixels = source
    big_w, big_h = round(width * scale), round(height * scale)
    out = [0] * (big_w * big_h)
    for y in range(big_h):
        src_y = min(height - 1, int(y / scale))
        row = pixels[src_y * width:src_y * width + width]
        base = y * big_w
        for x in range(big_w):
            out[base + x] = row[min(width - 1, int(x / scale))]
    big_nominal = round(nominal * scale)
    header = struct.pack(
        "<9I", 36, IMAGE_CHUNK, big_nominal, 1, big_w, big_h, round(xhot * scale), round(yhot * scale), 0
    )
    return big_nominal, header + struct.pack(f"<{big_w * big_h}I", *out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--source", default="/usr/share/icons/Adwaita/cursors/left_ptr")
    parser.add_argument("--root", help="theme parent directory (default: CURSOR_THEME_DIR)")
    parser.add_argument("--name", default="Blazon-Big")
    parser.add_argument("--scales", type=float, nargs="+", default=[1, 1.25, 1.5, 2, 3, 4])
    args = parser.parse_args()
    if args.root is None:
        try:
            args.root = load_settings(("CURSOR_THEME_DIR",))["CURSOR_THEME_DIR"]
        except (OSError, ValueError) as error:
            parser.error(str(error))

    source = largest_image(args.source)
    chunks = [scaled_chunk(source, scale) for scale in sorted(set(args.scales))]
    toc, body = b"", b""
    offset = 16 + 12 * len(chunks)
    for nominal, chunk in chunks:
        toc += struct.pack("<III", IMAGE_CHUNK, nominal, offset)
        offset += len(chunk)
        body += chunk

    cursors = os.path.join(args.root, args.name, "cursors")
    os.makedirs(cursors, exist_ok=True)
    with open(os.path.join(cursors, "left_ptr"), "wb") as handle:
        handle.write(b"Xcur" + struct.pack("<III", 16, 0x10000, len(chunks)) + toc + body)
    for alias in ALIASES:
        link = os.path.join(cursors, alias)
        if os.path.lexists(link):
            os.remove(link)
        os.symlink("left_ptr", link)
    with open(os.path.join(args.root, args.name, "index.theme"), "w") as handle:
        handle.write(f"[Icon Theme]\nName={args.name}\nComment=scaled from {args.source}\n")
    print(f"{args.name}: sizes {[nominal for nominal, _ in chunks]} from a {source[0]} px source, at {cursors}")


if __name__ == "__main__":
    main()
