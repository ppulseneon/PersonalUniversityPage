#!/usr/bin/env python3
"""Check the complete project's file sizes against the 3500 kB limit.

Run after any import or asset update: python3 scripts/check_size.py
Uses decimal kB (1000 bytes), so the check also satisfies a 3500 KiB limit.
Git history and macOS/Python service files are not part of the website.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 3_500_000
EXCLUDED = {'.git', '__pycache__', '.DS_Store'}


def main():
    files = [
        path for path in ROOT.rglob('*')
        if not EXCLUDED.intersection(path.relative_to(ROOT).parts)
        and path.is_file()
    ]
    size = sum(path.stat().st_size for path in files)
    print(f'Project: {size:,} bytes / {size / 1000:.2f} kB '
          f'({size / 1024:.2f} KiB), {len(files)} files')
    print(f'Limit: {LIMIT:,} bytes; remaining: {LIMIT - size:,} bytes')
    if size > LIMIT:
        print('ERROR: project exceeds 3500 kB.', file=sys.stderr)
        return 1
    print('OK: project is within the 3500 kB limit.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
