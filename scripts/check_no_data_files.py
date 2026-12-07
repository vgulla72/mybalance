"""Privacy guard: fail if personal data files are committed.

Blocks .zip, .xml, .ics and .csv files anywhere outside tests/fixtures/.
Run with: python scripts/check_no_data_files.py
"""

import subprocess
import sys

BLOCKED_SUFFIXES = (".zip", ".xml", ".ics", ".csv")
ALLOWED_PREFIX = "tests/fixtures/"


def find_violations(paths: list[str]) -> list[str]:
    return [
        p
        for p in paths
        if p.lower().endswith(BLOCKED_SUFFIXES) and not p.startswith(ALLOWED_PREFIX)
    ]


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def main() -> int:
    bad = find_violations(tracked_files())
    if bad:
        print("Privacy guard: these data files must not be committed:")
        for p in bad:
            print(f"  {p}")
        print("Keep personal data in data/ (git-ignored). Test files go in tests/fixtures/.")
        return 1
    print("Privacy guard: no data files committed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
