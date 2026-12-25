"""Unix-friendly template rendering command."""

import argparse
import sys
from pathlib import Path

from . import __version__
from .adapters import ADAPTERS
from .api import _render


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        prog="dbt-run-macro", description="Compile a SQL/Jinja template using dbt package macros.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("template", type=Path, help="SQL/Jinja template file")
    parser.add_argument(
        "--adapter", required=True, choices=tuple(ADAPTERS),
        help="dbt adapter used for SQL generation",
    )
    parser.add_argument(
        "--packages", nargs="+", action="extend", default=[], metavar="PACKAGE",
        help="Inline Hub/Git references or quoted JSON dependency objects; repeatable",
    )
    parser.add_argument("--vars", metavar="YAML", help="Native dbt variables as a YAML dictionary string (JSON accepted)")
    parser.add_argument("--dry-run", action="store_true", help="Describe generated files without compiling")
    parser.add_argument("--no-cache", action="store_true", help="Resolve dependencies without using the cache")
    parser.add_argument("--keep-project", action="store_true", help="Retain and report the generated project")
    options = parser.parse_args(argv)
    try:
        with options.template.open(encoding="utf-8", newline="") as stream:
            template = stream.read()
        sql = _render(
            template, options.packages, options.adapter, cli_vars=options.vars,
            dry_run=options.dry_run, no_cache=options.no_cache, keep_project=options.keep_project,
        )
    except (ValueError, OSError) as exc:
        print(f"dbt-run-macro: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"dbt-run-macro: {exc}", file=sys.stderr)
        return 1
    if not options.dry_run:
        sys.stdout.write(sql)
    return 0
