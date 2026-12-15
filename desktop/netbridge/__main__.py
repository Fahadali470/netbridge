"""python -m netbridge  ->  desktop window (use python -m netbridge.cli for the command line tool)."""

import sys


def _run() -> int:
    try:
        from netbridge.ui.app import main
    except ImportError as e:  # PySide6 not installed
        print(
            f"The NetBridge window needs PySide6 ({e}).\nInstall it with: pip install PySide6-Essentials",
            file=sys.stderr,
        )
        return 2
    return main()


if __name__ == "__main__":
    sys.exit(_run())
