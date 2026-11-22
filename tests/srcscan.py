"""Minimal source scanner shared by contract_snapshot.py and check_english.py.

Splits a source file into code, comment and string tokens. It is a heuristic
lexer, not a parser: good enough to tell identifiers from literals and prose.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKIP_DIRS = {
    "node_modules", "dist", ".next", "vendor", ".git", "_archived",
    "coverage", "build", ".agents", "bin", "__pycache__", ".vite", "generado",
    "snapshots", "migraciones", "migrations", "logs", "media", "certs",
}

C_LIKE = {".go", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".css"}
HASH_LIKE = {".py", ".sh"}
TEST_MARKERS = ("_test.go", ".test.", ".spec.", "/__tests__/", "/tests/", "/test/")


def is_test(path):
    text = "/" + str(path).replace("\\", "/")
    name = text.rsplit("/", 1)[-1]
    return any(m in text for m in TEST_MARKERS) or name.startswith("test_")


def walk(base, exts):
    base = Path(base)
    if not base.exists():
        return
    stack = [base]
    while stack:
        current = stack.pop()
        for entry in sorted(current.iterdir()):
            if entry.is_symlink():
                continue
            if entry.is_dir():
                top_level_assets = current == base and entry.name == "uploads"
                if entry.name not in SKIP_DIRS and not top_level_assets:
                    stack.append(entry)
            elif entry.suffix in exts:
                yield entry


def scan(text, ext):
    if ext in HASH_LIKE:
        return _scan_hash(text, python=ext == ".py")
    return _scan_c(text, line_comments=ext != ".css", escapes_in_backticks=ext != ".go")


def _scan_c(text, line_comments, escapes_in_backticks):
    out, buf, i, n = [], [], 0, len(text)

    def flush():
        if buf:
            out.append(("code", "".join(buf)))
            buf.clear()

    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if line_comments and two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            flush()
            out.append(("comment", text[i + 2:j]))
            i = j
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j
            flush()
            out.append(("comment", text[i + 2:j]))
            i = min(n, j + 2)
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            j = min(j, n)
            flush()
            out.append(("string", text[i + 1:j]))
            i = j + 1 if j < n and text[j] == c else j
        elif c == "/" and escapes_in_backticks and line_comments and _regex_end(text, i, _previous_significant(text, i)):
            end = _regex_end(text, i, _previous_significant(text, i))
            buf.append(text[i:end])
            i = end
        elif c == "`" and escapes_in_backticks:
            end, static, expressions = _template(text, i)
            flush()
            out.append(("string", static))
            for expression in expressions:
                out.extend(_scan_c(expression, line_comments, escapes_in_backticks))
            i = end
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 1
            j = min(j, n)
            flush()
            out.append(("string", text[i + 1:j]))
            i = j + 1
        elif c == "\\":
            buf.append(text[i:i + 2])
            i += 2
        else:
            buf.append(c)
            i += 1
    flush()
    return out


def _regex_end(text, i, previous):
    """If a JS regex literal starts at text[i] ('/'), return the index after it."""
    if not previous or previous not in "(,=:[!&|?{;":
        return None
    j, n, in_class = i + 1, len(text), False
    while j < n and text[j] != "\n":
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            return j + 1
        j += 1
    return None


def _previous_significant(text, i):
    j = i - 1
    while j >= 0 and text[j] in " \t":
        j -= 1
    return text[j] if j >= 0 else ""


def _template(text, start):
    """Parse a JS template literal opening at `start`.

    Returns (index after the closing backtick, static text with every
    interpolation reduced to ${}, list of interpolated expression sources).
    The expressions are code: they are scanned on their own so identifiers in
    them are not frozen as literal text, while strings inside them still are.
    """
    n, i = len(text), start + 1
    static, expressions = [], []
    while i < n and text[i] != "`":
        if text[i] == "\\":
            static.append(text[i:i + 2])
            i += 2
        elif text[i:i + 2] == "${":
            j, depth = i + 2, 1
            while j < n and depth:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "`":
                    j = _template(text, j)[0]
                    continue
                if ch == "/" and text[j + 1:j + 2] not in ("/", "*"):
                    end = _regex_end(text, j, _previous_significant(text, j))
                    if end:
                        j = end
                        continue
                if ch in "\"'":
                    k = j + 1
                    while k < n and text[k] != ch and text[k] != "\n":
                        k += 2 if text[k] == "\\" else 1
                    j = min(k + 1, n)
                    continue
                depth += ch == "{"
                depth -= ch == "}"
                j += 1
            expressions.append(text[i + 2:j - 1] if depth == 0 else text[i + 2:j])
            static.append("${}")
            i = j
        else:
            static.append(text[i])
            i += 1
    return min(i + 1, n), "".join(static), expressions


def _scan_hash(text, python):
    out, buf, i, n = [], [], 0, len(text)

    def flush():
        if buf:
            out.append(("code", "".join(buf)))
            buf.clear()

    while i < n:
        c = text[i]
        if c == "#" and (python or i == 0 or text[i - 1] in " \t\n;"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            flush()
            out.append(("comment", text[i + 1:j]))
            i = j
        elif python and text[i:i + 3] in ('"""', "'''"):
            quote = text[i:i + 3]
            j = text.find(quote, i + 3)
            j = n if j < 0 else j
            flush()
            out.append(("string", text[i + 3:j]))
            i = min(n, j + 3)
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and (not python or text[j] != "\n"):
                j += 2 if text[j] == "\\" and (python or c == '"') else 1
            j = min(j, n)
            flush()
            out.append(("string", text[i + 1:j]))
            i = j + 1
        elif c == "\\":
            buf.append(text[i:i + 2])
            i += 2
        else:
            buf.append(c)
            i += 1
    flush()
    return out


def code_only(tokens):
    """Code with every string blanked to "" and every comment dropped."""
    return "".join(v if k == "code" else '""' if k == "string" else "" for k, v in tokens)


def strings_with_context(tokens, tail_size=240):
    """Yield (preceding_code_tail, string_value) for every string literal."""
    tail = ""
    for kind, value in tokens:
        if kind == "code":
            tail = (tail + value)[-tail_size:]
        elif kind == "string":
            yield tail, value
            tail = (tail + '""')[-tail_size:]


_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")


def words(identifier):
    """Split camelCase / snake_case / kebab-case into lowercase words."""
    return [w.lower() for part in re.split(r"[^A-Za-z]+", identifier) for w in _WORD.findall(part)]


def read(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")
