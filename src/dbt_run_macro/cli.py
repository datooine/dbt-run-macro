"""Unix-friendly template rendering command."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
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
    parser.add_argument("--adapter", required=True, help="Adapter name (bigquery in v0.1)")
    parser.add_argument("--packages", required=True, type=Path, metavar="PATH", help="JSON file of dbt dependencies")
    parser.add_argument("--vars", metavar="YAML", help="Native dbt variables as a YAML dictionary string (JSON accepted)")
    parser.add_argument("--dry-run", action="store_true", help="Describe generated files without compiling")
    parser.add_argument("--no-cache", action="store_true", help="Resolve dependencies without using the cache")
    parser.add_argument("--keep-project", action="store_true", help="Retain and report the generated project")
    options = parser.parse_args(argv)
    try:
        packages = json.loads(options.packages.read_text(encoding="utf-8"))
        if not isinstance(packages, list):
            raise ValueError("--packages must contain a JSON list of dbt dependencies")
        with options.template.open(encoding="utf-8", newline="") as stream:
            template = stream.read()
        sql = _render(
            template, packages, options.adapter, cli_vars=options.vars,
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
