#!/usr/bin/env python3
"""Render the `lifemem demo` output to docs/media/demo.svg (Rich SVG export).

Run: uv run python scripts/render_demo_svg.py
"""

from __future__ import annotations

import os
from pathlib import Path

from rich.console import Console

from lifemem.demo import run_demo

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "docs" / "media" / "demo.svg"


def main() -> None:
    with open(os.devnull, "w", encoding="utf-8") as sink:
        console = Console(
            record=True,
            width=104,
            force_terminal=True,
            color_system="truecolor",
            file=sink,
        )
        run_demo(console=console)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        console.save_svg(str(OUTPUT), title="lifemem demo")
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
