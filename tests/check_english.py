#!/usr/bin/env python3
"""Ratchet for the English-code migration: counts Spanish left in code and
fails if any count goes up. UI copy (string literals, JSX text) is never
inspected: views stay in Spanish.

Categories, per repo:
  paths        files and folders named in Spanish
  identifiers  identifiers with a Spanish word, or with a word that is neither in english-vocab.txt
               (hunspell en_US + Go stdlib) nor in known-words.txt (project and library terms).
               Declarations in JS, every identifier elsewhere, class names in CSS.
  comments     comment lines written in Spanish
  test-names   describe/it/t.Run titles written in Spanish
  logs         zerolog messages written in Spanish (Go)
  docs         Markdown files written in Spanish

Usage:
  ops/tests/check_english.py                         compare with the baseline, exit 1 if anything grew
  ops/tests/check_english.py --update                record the current counts as the new baseline
  ops/tests/check_english.py --list admin-panel identifiers   print the offenders
"""
import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

from srcscan import ROOT, code_only, is_test, read, scan, strings_with_context, walk, words

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "snapshots" / "english-baseline.json"
REPOS = ["glamour-go", "admin-panel", "pos-frontend", "storefront-next", "ops", "print-agent"]
CATEGORIES = ["paths", "identifiers", "comments", "test-names", "logs", "docs"]
SOURCE_EXTS = {".go", ".js", ".jsx", ".mjs", ".cjs", ".css", ".py", ".sh"}
JS_EXTS = {".js", ".jsx", ".mjs", ".cjs"}
URL_DIRS = {"storefront-next": "src/app"}

SPANISH = {
    line.strip() for line in (HERE / "spanish-words.txt").read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.startswith("#")
}
def _wordlist(name):
    path = HERE / name
    if not path.exists():
        return set()
    return {l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}


ENGLISH = _wordlist("english-vocab.txt")
KNOWN = _wordlist("known-words.txt")
for _extra in sorted((HERE / "known-words.d").glob("*.txt")):
    KNOWN |= _wordlist(f"known-words.d/{_extra.name}")
STOPWORDS = {
    "el", "la", "los", "las", "del", "que", "para", "con", "una", "por", "se", "al", "en", "lo", "su",
    "como", "pero", "cuando", "sin", "ya", "esta", "este", "son", "hay", "cada", "desde", "hasta",
    "entre", "sobre", "porque", "donde", "solo", "si", "es", "un", "de", "y", "o", "no",
}
STRONG_STOPWORDS = STOPWORDS - {"si", "es", "un", "de", "y", "o", "no", "son", "sin", "en", "al", "la", "lo", "se"}
ACCENTS = re.compile(r"[áéíóúñÁÉÍÓÚÑ¿¡]")
IDENT = re.compile(r"[A-Za-z_$][\w$]*")

JS_DECL = [
    re.compile(r"\b(?:function\*?|class)\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)"),
]
JS_DESTRUCTURE = re.compile(r"\b(?:const|let|var)\s+([\{\[][^=;]*?[\}\]])\s*=", re.S)
JS_PARAMS = [
    re.compile(r"\bfunction\b[^(]*\(([^()]*)\)"),
    re.compile(r"\(([^()]*)\)\s*=>"),
    re.compile(r"([A-Za-z_$][\w$]*)\s*=>"),
]
JS_IMPORT = re.compile(r"\bimport\s+([^;\"']+?)\s+from\b", re.S)
SH_DECL = [
    re.compile(r"^\s*(?:local|declare(?:\s+-\w+)?|readonly|export)\s+([A-Za-z_][\w \t]*)", re.M),
    re.compile(r"^\s*([A-Za-z_]\w*)\+?=", re.M),
    re.compile(r"^\s*(?:function\s+)?([A-Za-z_]\w*)\s*\(\)", re.M),
    re.compile(r"\bfor\s+([A-Za-z_]\w*)\s+in\b"),
]
CSS_NAMES = re.compile(r"(?:\.|--)(-?[A-Za-z_][\w-]*)")
TEST_TITLE = re.compile(r"(?:\b(?:describe|it|test)(?:\.\w+)*|\bt\.Run|\bb\.Run)\(\s*$")
LOG_CALL = re.compile(r"\.\s*(?:Msg|Msgf)\(\s*$")


def plain(text):
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def spanish_word(word):
    return word in SPANISH or (word.endswith("es") and word[:-2] in SPANISH) or (word.endswith("s") and word[:-1] in SPANISH)


def english_word(word):
    if len(word) < 4 or word in ENGLISH or word in KNOWN:
        return True
    for suffix in ("s", "es", "ed", "d", "ing", "er", "ers", "ly", "able", "ies", "ied"):
        if word.endswith(suffix):
            stem = word[:-len(suffix)]
            if stem in ENGLISH or stem + "e" in ENGLISH or stem + "y" in ENGLISH or stem[:-1] in ENGLISH and stem[-1:] == stem[-2:-1]:
                return True
    return False


def offending_word(name):
    """First word of the identifier that is Spanish or not recognisably English."""
    for word in words(plain(name)):
        if spanish_word(word) or not english_word(word):
            return word
    return None


def spanish_identifier(name):
    return offending_word(name) is not None


def spanish_prose(text):
    if ACCENTS.search(text):
        return True
    tokens = re.findall(r"[a-zñ]+", plain(text.lower()))
    hits = [t for t in tokens if t in STOPWORDS]
    return len(hits) >= 2 and any(t in STRONG_STOPWORDS for t in hits) or any(spanish_word(t) for t in tokens) and len(hits) >= 1


def js_declared(code):
    names = set()
    for pattern in JS_DECL:
        names.update(pattern.findall(code))
    for block in JS_DESTRUCTURE.findall(code):
        for piece in block.strip("{}[] \n").split(","):
            target = piece.split("=")[0].split(":")[-1]
            names.update(IDENT.findall(target))
    for pattern in JS_PARAMS:
        for params in pattern.findall(code):
            for piece in re.split(r",", params):
                target = piece.split("=")[0].split(":")[-1]
                names.update(IDENT.findall(target))
    for clause in JS_IMPORT.findall(code):
        names.update(n for n in IDENT.findall(clause) if n not in {"as", "type"})
    return names


def declared(code, ext):
    if ext in JS_EXTS:
        return js_declared(code)
    if ext == ".sh":
        names = set()
        for pattern in SH_DECL:
            for match in pattern.findall(code):
                names.update(IDENT.findall(match))
        return names
    if ext == ".css":
        return set(CSS_NAMES.findall(code))
    return set(IDENT.findall(code))


def analyze(repo):
    base = ROOT / repo
    found = {category: [] for category in CATEGORIES}
    url_dir = URL_DIRS.get(repo)
    seen_dirs = set()

    for path in walk(base, SOURCE_EXTS | {".md"}):
        rel = path.relative_to(base)
        rel_text = rel.as_posix()

        parts = list(rel.parts)
        for depth, part in enumerate(parts):
            is_file = depth == len(parts) - 1
            prefix = "/".join(parts[:depth + 1])
            if url_dir and (prefix + "/").startswith(url_dir + "/") and not is_file:
                continue
            if not is_file:
                if prefix in seen_dirs:
                    continue
                seen_dirs.add(prefix)
            stem = part if not is_file else part.split(".")[0]
            if spanish_identifier(stem):
                found["paths"].append(prefix + ("" if is_file else "/"))

        text = read(path)
        if path.name == "GLOSSARY.md":
            continue
        if path.suffix == ".md":
            lines = [l for l in text.splitlines() if l.strip()]
            if lines and sum(1 for l in lines if spanish_prose(l)) >= max(2, len(lines) // 10):
                found["docs"].append(rel_text)
            continue

        tokens = scan(text, path.suffix)
        for name in sorted(declared(code_only(tokens), path.suffix)):
            if spanish_identifier(name):
                found["identifiers"].append(f"{rel_text}: {name}")
        for kind, value in tokens:
            if kind == "comment":
                for line in value.splitlines():
                    if spanish_prose(line):
                        found["comments"].append(f"{rel_text}: {line.strip()[:100]}")
        testing = is_test(rel)
        for tail, value in strings_with_context(tokens):
            if testing and TEST_TITLE.search(tail) and spanish_prose(value):
                found["test-names"].append(f"{rel_text}: {value[:100]}")
            elif path.suffix == ".go" and LOG_CALL.search(tail) and spanish_prose(value):
                found["logs"].append(f"{rel_text}: {value[:100]}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="record current counts as the baseline")
    parser.add_argument("--list", nargs="+", metavar=("REPO", "CATEGORY"), help="print offenders for a repo [and category]")
    args = parser.parse_args()

    if args.list:
        repo = args.list[0]
        wanted = args.list[1:] or CATEGORIES
        found = analyze(repo)
        for category in wanted:
            for item in found[category]:
                print(f"{category}\t{item}")
        return 0

    current = {}
    for repo in REPOS:
        if (ROOT / repo).exists():
            current[repo] = {category: len(items) for category, items in analyze(repo).items()}

    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    width = max(len(r) for r in current)
    print(f"{'repo':<{width}}  " + "  ".join(f"{c:>11}" for c in CATEGORIES))
    grew = []
    for repo, counts in current.items():
        cells = []
        for category in CATEGORIES:
            now, before = counts[category], baseline.get(repo, {}).get(category)
            mark = ""
            if before is not None and now > before:
                mark = f"(+{now - before})"
                grew.append(f"{repo}/{category}: {before} -> {now}")
            elif before is not None and now < before:
                mark = f"({now - before})"
            cells.append(f"{str(now) + mark:>11}")
        print(f"{repo:<{width}}  " + "  ".join(cells))
    totals = Counter()
    for counts in current.values():
        totals.update(counts)
    print(f"{'TOTAL':<{width}}  " + "  ".join(f"{totals[c]:>11}" for c in CATEGORIES))

    if args.update:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(f"\nbaseline written to {BASELINE.relative_to(ROOT)}")
        return 0
    if not baseline:
        print("\nno baseline yet: run with --update")
        return 1
    if grew:
        print("\nSpanish grew:\n  " + "\n  ".join(grew))
        return 1
    print("\nok: nothing grew")
    return 0


if __name__ == "__main__":
    sys.exit(main())
