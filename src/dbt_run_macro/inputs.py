"""Validate package declarations, templates, and native dbt variables."""

import json
import math

from jinja2 import Environment, TemplateSyntaxError

from .adapters import get_adapter
from .dependencies import parse_package

ENVIRONMENT = Environment(extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"])


def validate(template: str, packages: list, adapter: str, vars: dict | None) -> tuple[list, dict]:
    """Normalize inputs without evaluating or changing the SQL/Jinja template."""
    get_adapter(adapter)
    if not isinstance(template, str) or not template.strip():
        raise ValueError("template must be nonempty SQL/Jinja source text, not a file path object")
    if not isinstance(packages, list):
        raise ValueError("packages must be a list of dbt dependency declarations")
    entries = {}
    for index, package in enumerate(packages):
        try:
            entry = parse_package(package)
        except ValueError as exc:
            raise ValueError(f"packages[{index}]: {exc}") from exc
        entries.setdefault(json.dumps(entry, sort_keys=True), entry)
    variables = validate_vars(vars)
    try:
        ENVIRONMENT.parse(template)
    except TemplateSyntaxError as exc:
        raise ValueError(f"Malformed template at line {exc.lineno}: {exc.message}") from exc
    return list(entries.values()), variables


def validate_vars(value: dict | None) -> dict:
    """Keep SDK variables JSON-compatible for the native --vars argument."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("vars must be a JSON-compatible dictionary")
    active = set()

    def visit(item, path):
        if isinstance(item, (dict, list)):
            if id(item) in active:
                raise ValueError(f"Circular variable value at {path}")
            active.add(id(item))
            try:
                if isinstance(item, dict):
                    if any(not isinstance(key, str) for key in item):
                        raise ValueError(f"Variable object keys must be strings at {path}")
                    for key, child in item.items():
                        visit(child, f"{path}.{key}")
                else:
                    for index, child in enumerate(item):
                        visit(child, f"{path}[{index}]")
            finally:
                active.remove(id(item))
        elif item is None or isinstance(item, (str, bool)):
            return
        elif isinstance(item, int):
            if not -(2**63) <= item < 2**64:
                raise ValueError(
                    f"Integer outside dbt v2's JSON range at {path}: "
                    "use a value between -2**63 and 2**64 - 1, or pass it as a string"
                )
        elif isinstance(item, float) and math.isfinite(item):
            return
        else:
            raise ValueError(f"Expected a JSON-compatible variable value at {path}")

    visit(value, "vars")
    return value
