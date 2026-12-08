# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Stand-in for the image tools. Installed under each tool's name; logs its
arguments to $STUB_LOG and "optimizes" by truncating the input to
$STUB_RATIO_<TOOL> of its size (default 0.9). A ratio of "fail" exits 1.
$STUB_SLEEP_<TOOL> seconds: sleep first, as a slow tool."""

import json
import os
import sys
import time
from pathlib import Path


def after(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]


def main() -> int:
    tool = Path(sys.argv[0]).name
    args = sys.argv[1:]
    with open(os.environ["STUB_LOG"], "a") as log:
        log.write(json.dumps([tool, *args]) + "\n")
    time.sleep(float(os.environ.get(f"STUB_SLEEP_{tool.upper()}", "0")))
    ratio = os.environ.get(f"STUB_RATIO_{tool.upper()}", "0.9")
    if ratio == "fail":
        return 1

    out: str | None
    match tool:
        case "oxipng":
            src, out = args[-1], after(args, "--out")
        case "pngquant":
            src, out = args[-1], after(args, "--output")
        case "jpegtran":
            src, out = args[-1], after(args, "-outfile")
        case "gifsicle":
            src, out = args[-1], after(args, "-o")
        case "svgo":
            src, out = after(args, "-i"), after(args, "-o")
        case "jpegoptim":
            src, out = args[-1], None
        case "cwebp" | "gif2webp":
            out = after(args, "-o")
            src = args[args.index("-o") - 1]
        case "cjpegli":
            src, out = args[0], args[1]
        case _:   # avifenc, cjxl: ... SRC OUT
            src, out = args[-2], args[-1]

    data = Path(src).read_bytes()
    data = data[:int(len(data) * float(ratio))]
    if out is None:
        sys.stdout.buffer.write(data)
    else:
        Path(out).write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
