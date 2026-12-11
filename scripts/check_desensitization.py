#!/usr/bin/env python3
"""Scan tracked text, read-only SQLite values and optional artifacts without printing data.

This is a focused privacy check; run a dedicated secret scanner as well.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sqlite3
import subprocess


ROOT = Path(__file__).resolve().parents[1]
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
PATTERNS = {
    "china_mobile": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "local_user_path": re.compile(r"/(?:Users|home)/[^/\s]+|[A-Za-z]:\\Users\\[^\\\s]+"),
    "private_key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "bearer_credential": re.compile(r"\bBearer[ \t]+[A-Za-z0-9._~+/-]{16,}={0,2}", re.IGNORECASE),
}


def scan_text(value: str, counts: Counter, hits: Counter) -> None:
    for match in EMAIL.finditer(value):
        domain = match.group(1).lower()
        example = domain in {"example.com", "example.net", "example.org"} or domain.endswith(
            (".example", ".invalid", ".test", ".localhost")
        )
        if example:
            counts["example_emails"] += 1
        else:
            hits["non_example_email"] += 1
    for name, pattern in PATTERNS.items():
        hits[name] += len(pattern.findall(value))


def scan_sqlite(path: Path, counts: Counter, hits: Counter) -> None:
    counts["sqlite_files"] += 1
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only = ON")
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for table, definition in tables:
            counts["sqlite_tables"] += 1
            scan_text(definition or "", counts, hits)
            quoted = '"' + table.replace('"', '""') + '"'
            for row in connection.execute("SELECT * FROM " + quoted):
                counts["sqlite_rows"] += 1
                for value in row:
                    if isinstance(value, str):
                        counts["sqlite_text_cells"] += 1
                        scan_text(value, counts, hits)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", action="append", type=Path, default=[], help="Extra file or directory to scan")
    parser.add_argument("--output", type=Path, help="Write the same count-only JSON report to a file")
    args = parser.parse_args()
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT).split(b"\0")
    tracked = [entry.partition(b"\t") for entry in entries if entry]
    gitlinks = sum(metadata.startswith(b"160000 ") for metadata, _, _ in tracked)
    paths = {ROOT / name.decode() for metadata, _, name in tracked if not metadata.startswith(b"160000 ")}
    tracked_count = len(paths)
    for artifact in args.artifacts:
        if not artifact.exists():
            parser.error(f"Artifact path does not exist: {artifact}")
        paths.update(artifact.rglob("*") if artifact.is_dir() else [artifact])
    paths = {path.resolve() for path in paths if path.is_file() and not path.is_symlink()}
    counts = Counter({
        "tracked_files": tracked_count, "excluded_gitlinks": gitlinks, "scanned_files": 0, "text_files": 0, "sqlite_files": 0,
        "sqlite_tables": 0, "sqlite_rows": 0, "sqlite_text_cells": 0, "example_emails": 0,
        "other_binary_files": 0,
    })
    hits = Counter({name: 0 for name in ["non_example_email", *PATTERNS]})
    for path in sorted(paths):
        counts["scanned_files"] += 1
        content = path.read_bytes()
        if content.startswith(b"SQLite format 3\0"):
            scan_sqlite(path, counts, hits)
            continue
        try:
            value = content.decode("utf-8")
        except UnicodeDecodeError:
            counts["other_binary_files"] += 1
            continue
        counts["text_files"] += 1
        scan_text(value, counts, hits)
    report = json.dumps({"counts": dict(counts), "hits": dict(hits)}, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
    return int(any(hits.values()))


if __name__ == "__main__":
    raise SystemExit(main())
