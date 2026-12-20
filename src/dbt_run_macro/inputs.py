"""Validate render inputs and generate native dbt/Jinja source."""

import hashlib
import json
import math
import re

from jinja2 import Environment, TemplateSyntaxError, nodes

from .adapters import get_adapter
from .dependencies import parse_package

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
DESCRIPTORS = {"$relation", "$cte"}
ENVIRONMENT = Environment(extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"])
# Aliases are project-level macros, so they must not replace dbt/Jinja globals.
RESERVED_ALIASES = set(ENVIRONMENT.globals) | {
    "adapter", "api", "builtins", "config", "context", "data", "input_ctes",
    "var", "ref", "source", "return", "env_var", "log", "print", "exceptions",
    "modules", "flags", "target", "this", "model", "execute", "run_query",
    "statement", "load_result", "store_result", "store_raw_result", "validation",
    "graph", "results", "selected_resources", "invocation_id", "run_started_at",
    "dbt_version", "project_name", "schema", "database", "sql", "pre_hooks",
    "post_hooks", "fromjson", "tojson", "fromyaml", "toyaml", "set", "set_strict",
    "zip", "zip_strict", "as_bool", "as_number", "as_native", "as_text",
    "local_md5", "debug", "doc", "is_incremental", "dbt", "dbt_bigquery",
    "true", "false", "none", "True", "False", "None", "not",
    "generate_database_name", "generate_schema_name", "generate_alias_name",
    "get_where_subquery",
}


def validate(template: str, macros: list, adapter: str, context: dict | None) -> tuple[list, dict]:
    """Normalize bindings and context without executing template or package code."""
    selected = get_adapter(adapter)
    if not isinstance(template, str) or not template.strip():
        raise ValueError("template must be nonempty SQL/Jinja source text, not a file path object")
    if not isinstance(macros, list):
        raise ValueError("macros must be a list of macro bindings")
    bindings = []
    aliases = set()
    for index, binding in enumerate(macros):
        path = f"macros[{index}]"
        if not isinstance(binding, dict) or set(binding) - {"name", "alias", "package"}:
            raise ValueError(f"{path} must contain name, package, and optionally alias")
        name = binding.get("name")
        alias = binding.get("alias", name)
        for field, value in (("name", name), ("alias", alias)):
            if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
                raise ValueError(f"{path}.{field} must be an unqualified identifier")
        if alias in RESERVED_ALIASES or alias.startswith("__dbt_run_macro_"):
            raise ValueError(f"Reserved macro alias {alias!r} at {path}")
        if alias.startswith(("default__", f"{adapter}__")):
            raise ValueError(f"Macro alias {alias!r} would override adapter dispatch at {path}")
        if alias in aliases:
            raise ValueError(f"Duplicate macro alias {alias!r}")
        aliases.add(alias)
        try:
            package = parse_package(binding.get("package"))
        except ValueError as exc:
            raise ValueError(f"{path}.package: {exc}") from exc
        bindings.append({"name": name, "alias": alias, "package": package})
    if context is None:
        context = {}
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON object")
    active = set()

    def visit(value, path):
        if isinstance(value, (dict, list)):
            if id(value) in active:
                raise ValueError(f"Circular JSON value at {path}")
            active.add(id(value))
            try:
                if isinstance(value, dict):
                    if any(not isinstance(key, str) for key in value):
                        raise ValueError(f"JSON object keys must be strings at {path}")
                    reserved = DESCRIPTORS.intersection(value)
                    if reserved:
                        if len(value) != 1:
                            raise ValueError(f"A descriptor must contain exactly one key at {path}")
                        key = next(iter(reserved))
                        text = value[key]
                        if not isinstance(text, str) or not text.strip():
                            raise ValueError(f"{key} requires a nonempty string at {path}")
                        if key == "$relation":
                            selected.relation(text)
                    else:
                        for key, item in value.items():
                            visit(item, f"{path}.{key}")
                else:
                    for index, item in enumerate(value):
                        visit(item, f"{path}[{index}]")
            finally:
                active.remove(id(value))
        elif value is None or isinstance(value, (str, bool)):
            return
        elif isinstance(value, int):
            if not -(2**63) <= value < 2**64:
                raise ValueError(
                    f"Integer outside dbt v2's JSON range at {path}: "
                    "use a value between -2**63 and 2**64 - 1, or pass it as a string"
                )
        elif isinstance(value, float) and math.isfinite(value):
            return
        else:
            raise ValueError(f"Expected a JSON-compatible value at {path}")

    visit(context, "context")
    try:
        tree = ENVIRONMENT.parse(template)
    except TemplateSyntaxError as exc:
        raise ValueError(f"Malformed template at line {exc.lineno}: {exc.message}") from exc
    cte_calls = [
        call for call in tree.find_all(nodes.Call)
        if isinstance(call.node, nodes.Name) and call.node.name == "input_ctes"
    ]
    if any(call.args or call.kwargs or call.dyn_args or call.dyn_kwargs for call in cte_calls):
        raise ValueError("input_ctes() takes no arguments")
    if has_cte(context) and not cte_calls:
        raise ValueError("Templates with $cte context inputs must call input_ctes()")
    return bindings, context


def has_cte(value) -> bool:
    if isinstance(value, dict):
        return "$cte" in value or any(has_cte(item) for item in value.values())
    if isinstance(value, list):
        return any(has_cte(item) for item in value)
    return False


def literal(value) -> str:
    """Round-trip JSON through a quoted Jinja string, keeping native JSON types."""
    encoded = json.dumps(value, ensure_ascii=True, allow_nan=False)
    return f"fromjson({json.dumps(encoded, ensure_ascii=True)})"


def _prepare_context(template: str, adapter: str, context: dict) -> tuple[str, str]:
    seed = json.dumps([adapter, context, template], sort_keys=True, ensure_ascii=True)
    salt = 0
    while True:
        digest = hashlib.sha256(f"{salt}:{seed}".encode()).hexdigest()[:16]
        prefix = f"__dbt_run_macro_{digest}"
        if prefix not in seed:
            break
        salt += 1
    ctes = []

    def expression(value):
        if isinstance(value, dict):
            if "$relation" in value:
                database, schema, identifier = get_adapter(adapter).relation(value["$relation"])
                return (
                    f"api.Relation.create(database={literal(database)}, "
                    f"schema={literal(schema)}, identifier={literal(identifier)})"
                )
            if "$cte" in value:
                name = f"{prefix}_input_{len(ctes)}"
                ctes.append((name, value["$cte"]))
                return literal(name)
            return "{" + ", ".join(
                f"{literal(key)}: {expression(item)}" for key, item in value.items()
            ) + "}"
        if isinstance(value, list):
            return "[" + ", ".join(expression(item) for item in value) + "]"
        return literal(value)

    data = expression(context)
    definitions = ",\n".join(f"{name} AS (\n{sql}\n)" for name, sql in ctes)
    return data, definitions


def generate_model(template: str, adapter: str, context: dict) -> str:
    data, _ = _prepare_context(template, adapter, context)
    return "{% set data = " + data + " %}\n" + template


def generate_macros(
    bindings: list[dict], template: str = "", adapter: str = "bigquery", context: dict | None = None,
) -> str:
    """Generate real dbt wrappers, preserving native macro return values."""
    _, definitions = _prepare_context(template, adapter, context or {})
    source = [
        "{% macro input_ctes() %}{{ return(" + literal(definitions) + ") }}{% endmacro %}",
    ]
    for binding in bindings:
        namespace = binding["namespace"]
        if not IDENTIFIER.fullmatch(namespace):
            raise ValueError(f"Invalid dbt package namespace {namespace!r}")
        source.append(
            "{% macro " + binding["alias"] + "() %}"
            "{% if caller is defined %}{{ return("
            + namespace + "." + binding["name"] + "(*varargs, caller=caller, **kwargs)) }}"
            "{% else %}{{ return("
            + namespace + "." + binding["name"] + "(*varargs, **kwargs)) }}"
            "{% endif %}{% endmacro %}"
        )
    return "\n".join(source) + "\n"
