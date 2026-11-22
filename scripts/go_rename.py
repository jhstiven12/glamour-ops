#!/usr/bin/env python3
"""Batch, type-aware identifier renames for a Go module, driven by gopls.

Reads a mapping of `Old<TAB>New` (one per line, `#` comments allowed) and renames
every identifier called Old inside the given scope. Each occurrence is handed to
`gopls rename`, so references in other files follow, struct tags and string
literals are never touched, and a rename that would collide or capture another
name is refused and reported instead of applied.

A gopls daemon must be listening (one rename takes ~1.5 s against it):
  gopls -listen="unix;/tmp/gopls.sock" &

Usage (from the module root):
  go_rename.py --remote "unix;/tmp/gopls.sock" --map renames.tsv pkg internal/domain
  go_rename.py --remote ... --map renames.tsv --dry-run pkg
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from srcscan import scan, walk  # noqa: E402

IDENT_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def occurrences(text, name):
    """Yield (line, byte_column) of `name` used as an identifier in code."""
    for start_offset, kind, value in _tokens_with_offsets(text):
        if kind != "code":
            continue
        idx = value.find(name)
        while idx >= 0:
            before = value[idx - 1] if idx else " "
            after = value[idx + len(name)] if idx + len(name) < len(value) else " "
            if before not in IDENT_CHARS and after not in IDENT_CHARS:
                absolute = start_offset + idx
                line = text.count("\n", 0, absolute) + 1
                line_start = text.rfind("\n", 0, absolute) + 1
                yield line, len(text[line_start:absolute].encode("utf-8")) + 1
            idx = value.find(name, idx + len(name))


def _tokens_with_offsets(text):
    """Re-align scanner tokens with their offsets in the original text."""
    cursor = 0
    for kind, value in scan(text, ".go"):
        found = text.find(value, cursor) if value else cursor
        if found < 0:
            found = cursor
        yield found, kind, value
        cursor = found + len(value)


def go_files(scope):
    for entry in scope:
        path = Path(entry)
        if path.is_file():
            yield path
        else:
            yield from walk(path, {".go"})


def rename(remote, position, new, dry_run):
    cmd = ["gopls", f"-remote={remote}", "rename", "-d" if dry_run else "-w", position, new]
    result = subprocess.run(cmd, capture_output=True, text=True)
    noise = "while diagnosing orphaned files"
    errors = [line for line in result.stderr.splitlines() if line.strip() and noise not in line]
    return result.returncode == 0 and not errors, " ".join(errors)[:300]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--remote", required=True, help='gopls daemon address, e.g. "unix;/tmp/gopls.sock"')
    parser.add_argument("--map", required=True, help="TSV file with Old<TAB>New")
    parser.add_argument("--dry-run", action="store_true", help="ask gopls for diffs without writing")
    parser.add_argument("scope", nargs="+", help="files or directories to search for the old names")
    args = parser.parse_args()

    pairs = []
    for raw in Path(args.map).read_text(encoding="utf-8").splitlines():
        line = raw.split("#")[0].strip()
        if line:
            old, new = line.split()
            pairs.append((old, new))

    done, failed = 0, []
    for old, new in pairs:
        skipped = set()
        while True:
            target = None
            for path in go_files(args.scope):
                text = path.read_text(encoding="utf-8")
                if old not in text:
                    continue
                for line, column in occurrences(text, old):
                    if (str(path), line, column) not in skipped:
                        target = (str(path), line, column)
                        break
                if target:
                    break
            if not target:
                break
            ok, error = rename(args.remote, "{}:{}:{}".format(*target), new, args.dry_run)
            if ok and not args.dry_run:
                done += 1
            else:
                skipped.add(target)
                if not ok:
                    failed.append(f"{old} -> {new} at {target[0]}:{target[1]}: {error}")
                else:
                    done += 1
    print(f"renames applied: {done}")
    if failed:
        print(f"refused by gopls: {len(failed)}")
        for item in failed:
            print("  " + item)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
