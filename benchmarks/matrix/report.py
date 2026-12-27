"""Render sibling */results.json files as a Markdown compatibility matrix."""

import argparse
import html
import json
import re
from pathlib import Path
from urllib.parse import quote


FIELDS = ("project", "revision", "reference", "engine", "status", "tests", "detail")


def read_rows(root):
    for path in sorted(root.glob("*/results.json")):
        source = path.relative_to(root).as_posix()
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"{source}: {error}") from error
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{source}: expected a nonempty array")
        for index, row in enumerate(rows, 1):
            where = f"{source} row {index}"
            if not isinstance(row, dict):
                raise ValueError(f"{where}: expected an object")
            for field in FIELDS:
                value = row.get(field)
                if field == "tests":
                    if type(value) is not int or value < 0:
                        raise ValueError(f"{where}: tests must be a nonnegative integer")
                elif not isinstance(value, str) or (field != "detail" and not value.strip()):
                    raise ValueError(f"{where}: invalid or missing {field}")
            if row["status"] not in ("match", "blocked", "mismatch"):
                raise ValueError(f"{where}: invalid status")
            yield row, source


def cell(value):
    text = html.escape(str(value), quote=False)
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", "<br>".join(text.splitlines()))


def report(root, expected=None, *, standalone=False):
    statuses = {}
    lines = []
    for row, source in read_rows(root):
        statuses.setdefault(row["project"], set()).add(row["status"])
        cells = [cell(row[field]) for field in FIELDS]
        cells.append(f"[results]({quote(source)})")
        lines.append("| " + " | ".join(cells) + " |")

    count = len(statuses)
    if expected is not None and count != expected:
        raise ValueError(f"expected {expected} projects, found {count}")
    if not count:
        raise ValueError("no */results.json files found")
    full = sum(group == {"match"} for group in statuses.values())
    none = sum("match" not in group for group in statuses.values())
    note = "Test counts are per row and may overlap. A match covers the selected workload and setup only."
    if not standalone:
        note += " See [method and limits](README.md)."
    return "\n".join([
        "# Compatibility matrix", "",
        f"Projects: {count}. All rows match: {full}. Partial: {count - full - none}. No match: {none}.",
        "", note, "",
        "| Project | Revision | Reference | Engine | Status | Tests | Detail | Source |",
        "| --- | --- | --- | --- | --- | ---: | --- | --- |",
        *lines,
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-projects", type=int, metavar="N",
                        help="require exactly N distinct projects")
    args = parser.parse_args()
    try:
        print(report(Path(__file__).resolve().parent, args.expect_projects))
    except (OSError, ValueError) as error:
        parser.error(str(error))
