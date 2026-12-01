#!/usr/bin/env python3
import io
import json
import os
import re
import sys
import tokenize
from pathlib import Path

EXTS = {".go", ".py", ".sh", ".ts", ".js", ".mjs", ".rs"}
IGNORE_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    "target",
    "dist",
    ".venv",
    "__pycache__",
    ".agents",
    ".claude",
    ".codex",
}

GO_DIRECTIVE = re.compile(r"^//(?:go:| \+build\b|nolint\b|line )")
RS_DIRECTIVE = re.compile(r"^//\s*(?:rustfmt::|clippy::)")
JS_DIRECTIVE = re.compile(
    r"^(?://\s*(?:@ts-expect-error|@ts-ignore|@ts-nocheck|@ts-check|oxlint-disable|eslint-disable|prettier-ignore)|///\s*<reference|/\*\s*(?:oxlint-disable|eslint-disable|v8 ignore|istanbul ignore|c8 ignore))"
)
PY_DIRECTIVE = re.compile(
    r"^#\s*(?:noqa\b|type:\s*ignore\b|pylint:|pragma:|fmt:|ruff:|mypy:|pyright:|-\*-\s*coding:|coding[:=])"
)
SH_DIRECTIVE = re.compile(r"^#\s*shellcheck\b")

REGEX_PREV_KEYWORDS = {
    "return",
    "case",
    "throw",
    "in",
    "of",
    "typeof",
    "void",
    "delete",
    "new",
    "yield",
    "await",
    "else",
    "do",
}
REGEX_PREV_CHARS = set("([{:;,=!?&|+-*%^~<>")
HEREDOC_RE = re.compile(r"<<(-?)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z_][A-Za-z0-9_]*))")


def is_directive(ext: str, line: int, text: str) -> bool:
    if line == 1 and text.startswith("#!"):
        return True
    if ext == ".go":
        return bool(GO_DIRECTIVE.match(text))
    if ext == ".rs":
        return bool(RS_DIRECTIVE.match(text))
    if ext in (".js", ".ts", ".mjs"):
        return bool(JS_DIRECTIVE.match(text))
    if ext == ".py":
        return bool(PY_DIRECTIVE.match(text))
    if ext == ".sh":
        return bool(SH_DIRECTIVE.match(text))
    return False


def can_start_regex(text: str, pos: int) -> bool:
    j = pos - 1
    while j >= 0 and text[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    if text[j] in REGEX_PREV_CHARS:
        return True
    if text[j].isalnum() or text[j] in "_$":
        k = j
        while k >= 0 and (text[k].isalnum() or text[k] in "_$"):
            k -= 1
        return text[k + 1 : j + 1] in REGEX_PREV_KEYWORDS
    return False


def scan_c_like(text: str, ext: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    line = 1
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch == '"' or (ch == "'" and ext in (".js", ".ts", ".mjs")):
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    if text[i + 1] == "\n":
                        line += 1
                    i += 2
                elif text[i] == quote:
                    i += 1
                    break
                else:
                    if text[i] == "\n":
                        line += 1
                    i += 1
        elif ch == "'" and ext == ".go":
            i += 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    i += 2
                elif text[i] == "'":
                    i += 1
                    break
                else:
                    if text[i] == "\n":
                        line += 1
                    i += 1
        elif ch == "'" and ext == ".rs":
            if i + 2 < n and text[i + 1] == "\\":
                j = i + 2
                while j < n and text[j] not in "'\n":
                    j += 1
                i = j + 1 if j < n and text[j] == "'" else i + 1
            elif i + 2 < n and text[i + 2] == "'":
                i += 3
            else:
                i += 1
        elif ch == "`" and ext in (".go", ".js", ".ts", ".mjs"):
            i += 1
            while i < n:
                if ext != ".go" and text[i] == "\\" and i + 1 < n:
                    if text[i + 1] == "\n":
                        line += 1
                    i += 2
                elif text[i] == "`":
                    i += 1
                    break
                else:
                    if text[i] == "\n":
                        line += 1
                    i += 1
        elif ext == ".rs" and ch == "r" and i + 1 < n and text[i + 1] in '"#':
            j = i + 1
            hashes = 0
            while j < n and text[j] == "#":
                hashes += 1
                j += 1
            if j < n and text[j] == '"':
                j += 1
                end_seq = '"' + "#" * hashes
                idx = text.find(end_seq, j)
                if idx == -1:
                    line += text[i:].count("\n")
                    i = n
                else:
                    line += text[i : idx + len(end_seq)].count("\n")
                    i = idx + len(end_seq)
            else:
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            start_line = line
            j = i
            while j < n and text[j] != "\n":
                j += 1
            comments.append((start_line, text[i:j]))
            i = j
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            start_line = line
            j = i + 2
            depth = 1
            while j < n and depth > 0:
                if ext == ".rs" and text[j] == "/" and j + 1 < n and text[j + 1] == "*":
                    depth += 1
                    j += 2
                elif text[j] == "*" and j + 1 < n and text[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    if text[j] == "\n":
                        line += 1
                    j += 1
            comments.append((start_line, text[i:j]))
            i = j
        elif ch == "/" and ext in (".js", ".ts", ".mjs") and can_start_regex(text, i):
            i += 1
            in_class = False
            while i < n and text[i] != "\n":
                if text[i] == "\\" and i + 1 < n:
                    i += 2
                elif text[i] == "[":
                    in_class = True
                    i += 1
                elif text[i] == "]":
                    in_class = False
                    i += 1
                elif text[i] == "/" and not in_class:
                    i += 1
                    while i < n and text[i].isalpha():
                        i += 1
                    break
                else:
                    i += 1
        else:
            i += 1
    return comments


def scan_py(text: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT:
            comments.append((tok.start[0], tok.string))
    return comments


def scan_sh(text: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    heredoc_end: str | None = None
    heredoc_strip_tabs = False
    for idx, line_text in enumerate(text.splitlines(), 1):
        if heredoc_end is not None:
            candidate = line_text.lstrip("\t") if heredoc_strip_tabs else line_text
            if candidate == heredoc_end:
                heredoc_end = None
            continue
        in_sq = False
        in_dq = False
        i = 0
        n = len(line_text)
        code_end = n
        while i < n:
            c = line_text[i]
            if c == "\\" and not in_sq and i + 1 < n:
                i += 2
                continue
            if c == "'" and not in_dq:
                in_sq = not in_sq
            elif c == '"' and not in_sq:
                in_dq = not in_dq
            elif c == "#" and not in_sq and not in_dq:
                if i == 0 or line_text[i - 1] in " \t;|&()":
                    comments.append((idx, line_text[i:]))
                    code_end = i
                    break
            i += 1
        m = HEREDOC_RE.search(line_text[:code_end])
        if m:
            heredoc_strip_tabs = m.group(1) == "-"
            heredoc_end = m.group(2) or m.group(3) or m.group(4)
    return comments


def scan_file(path: Path) -> list[tuple[int, str]]:
    ext = path.suffix
    text = path.read_text(encoding="utf-8")
    if ext == ".py":
        raw = scan_py(text)
    elif ext == ".sh":
        raw = scan_sh(text)
    else:
        raw = scan_c_like(text, ext)
    return [(ln, body) for ln, body in raw if not is_directive(ext, ln, body)]


def collect_counts(root: Path) -> tuple[dict[str, int], dict[str, list[tuple[int, str]]]]:
    counts: dict[str, int] = {}
    details: dict[str, list[tuple[int, str]]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS)
        for fname in sorted(filenames):
            p = Path(dirpath) / fname
            if p.suffix not in EXTS:
                continue
            rel = p.relative_to(root).as_posix()
            found = scan_file(p)
            if found:
                counts[rel] = len(found)
                details[rel] = found
    return counts, details


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    baseline_path = root / "scripts" / "comments-baseline.json"
    baseline: dict[str, int] = json.loads(baseline_path.read_text(encoding="utf-8"))
    counts, details = collect_counts(root)

    errors: list[str] = []
    for path, count in sorted(counts.items()):
        allowed = baseline.get(path, 0)
        if count > allowed:
            errors.append(f"{path}: {count} non-directive comment(s) (baseline {allowed})")
            for ln, body in details[path][:5]:
                preview = body.splitlines()[0][:100]
                errors.append(f"  L{ln}: {preview}")

    for path, allowed in sorted(baseline.items()):
        actual = counts.get(path, 0)
        if actual < allowed:
            errors.append(
                f"{path}: baseline is stale ({allowed} -> {actual}); tighten scripts/comments-baseline.json"
            )

    if errors:
        print("Non-directive comments check failed:", file=sys.stderr)
        for line in errors:
            print(line, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
