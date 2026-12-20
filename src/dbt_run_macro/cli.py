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
    parser.add_argument("--macros", required=True, type=Path, metavar="PATH", help="JSON file of macro bindings")
    parser.add_argument("--context", type=Path, metavar="PATH", help="JSON object file exposed as data")
    parser.add_argument("--dry-run", action="store_true", help="Describe generated files without compiling")
    parser.add_argument("--no-cache", action="store_true", help="Resolve dependencies without using the cache")
    parser.add_argument("--keep-project", action="store_true", help="Retain and report the generated project")
    options = parser.parse_args(argv)
    try:
        bindings = json.loads(options.macros.read_text(encoding="utf-8"))
        if not isinstance(bindings, list):
            raise ValueError("--macros must contain a JSON list of macro bindings")
        context = None
        if options.context:
            context = json.loads(options.context.read_text(encoding="utf-8"))
            if not isinstance(context, dict):
                raise ValueError("--context must contain a JSON object")
        template = options.template.read_text(encoding="utf-8")
        sql = _render(
            template, bindings, options.adapter, context=context,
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
