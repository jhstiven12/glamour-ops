#!/usr/bin/env python3
"""Freeze everything the outside world can observe, so that renaming code to
English can be proven not to change it.

Go backend: struct tags (json/bson), registered routes and every string literal
that is not a log line or CLI output (collections, error codes, Redis keys,
headers, stored enum values, user-facing messages, e-mail templates).

Frontends: every string literal outside tests, imports and console calls
(API paths, storage keys, UI copy) plus JSX text.

Usage (from anywhere):
  ops/tests/contract_snapshot.py            compare against the baseline, exit 1 on any diff
  ops/tests/contract_snapshot.py --update   rewrite the baseline (only when a change is intended)
  ops/tests/contract_snapshot.py --only glamour-go admin-panel

CSS class and custom-property names live inside string literals. To rename them,
list every old and new token in snapshots/css-renames/<repo>.tsv (`old<TAB>new`):
the baseline is compared as if exactly those tokens had been renamed, so any
other change to a string still shows up.
"""
import argparse
import difflib
import re
import sys
from collections import Counter
from pathlib import Path

import srcscan
from srcscan import code_only, is_test, read, scan, strings_with_context, walk

ROOT = srcscan.ROOT

BASELINE = Path(__file__).resolve().parent / "snapshots" / "contracts"

GO_REPOS = ["glamour-go", "print-agent"]
JS_REPOS = ["admin-panel", "pos-frontend", "storefront-next"]
JS_EXTS = {".js", ".jsx", ".mjs"}

GO_TAG = re.compile(r'\b(json|bson|form|query|param|validate):"([^"]*)"')
GO_ROUTE = re.compile(r'\.(Get|Post|Put|Patch|Delete|Head|Options|All|Group)\(\s*$')
GO_INTERNAL_OUTPUT = re.compile(
    r'(?:\.\s*(?:Msg|Msgf|Str|Strs|Int|Int64|Uint|Uint64|Bool|Dur|Time|Float64|Interface|Any|Stringer|Bytes|Hex|RawJSON|AnErr)'
    r'|fmt\.F?[Pp]rint(?:f|ln)?|log\.\w+|flag\.\w+)\((?:[^()"]|"")*$'
)
GO_IMPORT = re.compile(r'(?:^|\n)\s*import\s*(?:\((?:\s|""|[\w.]+)*|\s(?:[\w.]+\s+)?)$')
JS_IGNORED_CONTEXT = re.compile(
    r'(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*|\bconsole\.\w+\([^()"]*|\bvi\.mock\(\s*)$'
)
JSX_TEXT = re.compile(r'(?:<[A-Za-z/][^<>]*>([^<>{}]+)(?=</|<[A-Za-z]|\{)|\}([^<>{}]+)(?=</))')
JSX_CODE = re.compile(
    r"[=;|&]|\"\"|\)\s*$|^\s*[)\]]|[(,]\s*$|\s[?:]\s*$"
    r"|^\s*(?:return|export|import|const|let|var|function|class|if|else|case|default|async|await|new|throw)\b"
)


CSS_RENAMES = Path(__file__).resolve().parent / "snapshots" / "css-renames"
CSS_TOKEN = re.compile(r"(?:--)?[A-Za-z_][A-Za-z0-9_-]*")


def css_renames(repo):
    """Approved CSS class / custom-property renames for a repo: {old token: new token}."""
    path = CSS_RENAMES / f"{repo}.tsv"
    if not path.exists():
        return {}
    pairs = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#")[0].split()
        if len(line) == 2:
            pairs[line[0]] = line[1]
    return pairs


def apply_css_renames(content, renames):
    """Rewrite a baseline file as if the approved CSS tokens had been renamed."""
    counter = Counter()
    for line in content.splitlines():
        count, value = line.split("\t", 1)
        counter[CSS_TOKEN.sub(lambda m: renames.get(m.group(0), m.group(0)), value)] += int(count)
    return "".join(f"{count}\t{value}\n" for value, count in sorted(counter.items()))


def render(counter):
    return "".join(f"{count}\t{value!r}\n" for value, count in sorted(counter.items()))


def snapshot_go(repo):
    tags, routes, literals = Counter(), Counter(), Counter()
    for path in walk(ROOT / repo, {".go"}):
        if is_test(path.relative_to(ROOT)):
            continue
        for tail, value in strings_with_context(scan(read(path), ".go")):
            if GO_IMPORT.search(tail):
                continue
            for kind, tag in GO_TAG.findall(value):
                tags[f"{kind}:{tag}"] += 1
            route = GO_ROUTE.search(tail)
            if route:
                routes[f"{route.group(1).upper()} {value}"] += 1
            if not GO_INTERNAL_OUTPUT.search(tail):
                literals[value] += 1
    return {"struct-tags": tags, "routes": routes, "strings": literals}


def snapshot_js(repo):
    literals, jsx = Counter(), Counter()
    for path in walk(ROOT / repo / "src", JS_EXTS):
        if is_test(path.relative_to(ROOT)):
            continue
        tokens = scan(read(path), path.suffix)
        for tail, value in strings_with_context(tokens):
            if value and not JS_IGNORED_CONTEXT.search(tail):
                literals[value] += 1
        for after_tag, after_brace in JSX_TEXT.findall(code_only(tokens)):
            text = " ".join((after_tag or after_brace).split())
            if re.search(r"[A-Za-zÀ-ÿ]{2}", text) and not JSX_CODE.search(text):
                jsx[text] += 1
    return {"strings": literals, "jsx-text": jsx}


def build(repos):
    files = {}
    for repo in repos:
        if not (ROOT / repo).exists():
            continue
        parts = snapshot_go(repo) if repo in GO_REPOS else snapshot_js(repo)
        for name, counter in parts.items():
            files[f"{repo}.{name}.txt"] = render(counter)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="rewrite the baseline")
    parser.add_argument("--only", nargs="+", choices=GO_REPOS + JS_REPOS, help="limit to these repos")
    parser.add_argument("--root", help="scan this folder instead of the GLAMOUR root (e.g. worktrees of main)")
    args = parser.parse_args()
    if args.root:
        global ROOT
        ROOT = Path(args.root).resolve()

    files = build(args.only or GO_REPOS + JS_REPOS)

    if args.update:
        BASELINE.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            (BASELINE / name).write_text(content, encoding="utf-8")
            print(f"written  {name}  ({content.count(chr(10))} entries)")
        return 0

    changed = 0
    for name, content in files.items():
        target = BASELINE / name
        if not target.exists():
            print(f"MISSING  {name}: no baseline, run with --update")
            changed += 1
            continue
        old = target.read_text(encoding="utf-8")
        renames = css_renames(name.split(".")[0]) if name.endswith(".strings.txt") else {}
        if renames:
            old = apply_css_renames(old, renames)
            content = apply_css_renames(content, {})
        if old == content:
            print(f"ok       {name}")
            continue
        changed += 1
        print(f"CHANGED  {name}")
        diff = difflib.unified_diff(old.splitlines(), content.splitlines(), "baseline", "current", lineterm="", n=0)
        for line in diff:
            if not line.startswith(("---", "+++", "@@")):
                print("   " + line)
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
