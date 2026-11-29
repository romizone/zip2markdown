"""Where Zip2Markdown keeps things between runs."""

from __future__ import annotations

import os
from pathlib import Path


def same_file(a: Path, b: Path) -> bool:
    """True when both paths name one existing file (also across letter case on APFS)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


GENERATOR_LINE = 'generator: "Zip2Markdown '


def made_by_zip2markdown(path: Path) -> bool:
    """True when ``path`` is a Markdown file this tool wrote earlier (its YAML front
    matter names Zip2Markdown as generator). Such a file may be replaced by a new
    conversion; any other file is the user's own and must never be overwritten."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 20).decode("utf-8", "replace")
    except OSError:
        return False
    lines = head.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        return False
    for line in lines[1:]:
        line = line.rstrip("\r")
        if line == "---":
            break
        if line.startswith(GENERATOR_LINE):
            return True
    return False


def input_size(path: Path) -> int:
    """Bytes an input brings in: a file's size (a ZIP counts as itself), or everything
    inside a folder, hidden files and folders left out like the conversion does."""
    try:
        if not path.is_dir():
            return path.stat().st_size
    except OSError:
        return 0
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.startswith("."):
                continue
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:         # broken symlink, file gone
                pass
    return total


def largest_input(inputs: list[Path]) -> Path:
    """The input a merged result is named after: the largest; on a tie the earlier one."""
    return max(inputs, key=input_size)      # max keeps the first of equal keys


def free_output(candidate: Path, inputs: list[Path]) -> Path:
    """``candidate``, or ``<name> (Markdown).md`` beside it when that name is taken:
    by one of the inputs (converting ``catatan.md`` must never overwrite ``catatan.md``
    itself) or by an existing file that Zip2Markdown did not write (the user's own
    ``laporan.md`` must survive converting ``laporan.txt``). An earlier result of this
    tool is replaced, so converting again does not pile up copies."""
    stem, n = candidate.stem, 1
    while any(same_file(candidate, p) for p in inputs) or (
            os.path.lexists(candidate) and not made_by_zip2markdown(candidate)):
        n += 1
        suffix = " (Markdown)" if n == 2 else f" (Markdown {n - 1})"
        candidate = candidate.with_name(f"{stem}{suffix}.md")
    return candidate


def cache_dir() -> Path | None:
    """~/Library/Caches/Zip2Markdown (LibreOffice profiles, the spare OCR helper),
    or None when it cannot be created. ``ZIP2MD_CACHE`` overrides it (tests)."""
    try:
        d = Path(os.environ.get("ZIP2MD_CACHE") or Path.home() / "Library" / "Caches" / "Zip2Markdown")
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        return None
