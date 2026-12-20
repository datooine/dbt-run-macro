"""Reject catalog-dependent rendering that dbt v2 can silently stub out."""

from jinja2 import Environment, TemplateSyntaxError, nodes
from jinja2.ext import Extension

# --no-introspect rejects executed SQL, but some native catalog methods return
# placeholder values instead. Reject their use before exposing compiled SQL.
CATALOG_METHODS = frozenset({
    "get_columns_in_relation", "get_missing_columns", "get_relation", "load_relation",
    "list_relations", "list_relations_without_caching", "list_schemas",
    "check_schema_exists", "already_exists", "get_catalog", "get_catalog_by_relations",
    "get_relations_by_pattern", "get_relations_by_prefix",
    "expand_target_column_types", "get_relation_last_modified",
})


class DbtMacroBlocks(Extension):
    """Keep dbt's macro block bodies visible to the compatibility visitor."""

    tags = {"test", "materialization"}

    def parse(self, parser):
        token = next(parser.stream)
        if token.value == "test":
            macro = nodes.Macro(lineno=token.lineno)
            macro.name = parser.parse_assign_target(name_only=True).name
            parser.parse_signature(macro)
            macro.body = parser.parse_statements(("name:endtest",), drop_needle=True)
            return macro
        # Materialization headers declare adapter/language metadata rather than
        # a Jinja callable signature. Its executable statements are in the body.
        while parser.stream.current.type != "block_end":
            if parser.stream.current.type == "eof":
                parser.fail("Unclosed materialization block", token.lineno)
            next(parser.stream)
        body = parser.parse_statements(("name:endmaterialization",), drop_needle=True)
        return nodes.Scope(body, lineno=token.lineno)


def validate_catalog_access(manifest: dict, model: dict):
    """Check only the wrapper and macros in its dbt dependency graph.

    This is a conservative compatibility check, not an execution sandbox: even
    a catalog lookup in a conditional branch makes a reachable macro unsupported.
    Comments, raw blocks, and quoted strings are ordinary data.
    """
    environment = Environment(extensions=[
        "jinja2.ext.do", "jinja2.ext.loopcontrols", DbtMacroBlocks,
    ])
    namespaces = {key.split(".")[1] for key in manifest.get("macros", {})}
    pending = [(model["unique_id"], model)]
    visited = set()
    while pending:
        unique_id, resource = pending.pop()
        if unique_id in visited:
            continue
        visited.add(unique_id)
        source = resource.get("macro_sql", resource.get("raw_code", ""))
        try:
            tree = environment.parse(source)
        except TemplateSyntaxError as exc:
            raise RuntimeError(f"Cannot validate SQL-generating macro {unique_id}: {exc}") from exc
        aliases = {"adapter"}

        def is_adapter(value):
            return (
                isinstance(value, nodes.Name) and value.name in aliases
                or isinstance(value, nodes.Getattr)
                and isinstance(value.node, nodes.Name) and value.node.name == "context"
                and value.attr == "adapter"
                or isinstance(value, nodes.Getitem)
                and isinstance(value.node, nodes.Name) and value.node.name == "context"
                and isinstance(value.arg, nodes.Const) and value.arg.value == "adapter"
            )

        # Also cover a local alias or a stored bound method, without evaluating
        # package code or any user argument strings.
        assignments = list(tree.find_all(nodes.Assign))
        for _ in range(len(assignments)):
            for assignment in assignments:
                if isinstance(assignment.target, nodes.Name) and is_adapter(assignment.node):
                    aliases.add(assignment.target.name)
        callees = {id(call.node) for call in tree.find_all(nodes.Call)}
        parameters = {argument.name for macro in tree.find_all(nodes.Macro) for argument in macro.args}
        for expression in tree.find_all((nodes.Getattr, nodes.Getitem, nodes.Filter)):
            method = None
            known_adapter = is_adapter(expression.node)
            # A helper can receive the adapter under any formal argument name.
            # Catalog-named calls are unsupported on unknown receivers as well;
            # ordinary JSON fields with those names remain ordinary data.
            package_namespace = (
                isinstance(expression.node, nodes.Name)
                and expression.node.name in namespaces
                and expression.node.name not in parameters
            )
            called = id(expression) in callees and not package_namespace
            if isinstance(expression, nodes.Getattr) and (known_adapter or called):
                method = expression.attr
            elif isinstance(expression, nodes.Getitem) and (known_adapter or called):
                method = expression.arg.value if isinstance(expression.arg, nodes.Const) else None
                if known_adapter and not isinstance(method, str):
                    method = "<dynamic lookup>"
            elif (
                isinstance(expression, nodes.Filter) and expression.name == "attr"
                and (known_adapter or called)
            ):
                argument = expression.args[0] if expression.args else None
                method = argument.value if isinstance(argument, nodes.Const) else None
                if known_adapter and not isinstance(method, str):
                    method = "<dynamic lookup>"
            if method in CATALOG_METHODS or method == "<dynamic lookup>":
                raise RuntimeError(
                    "Warehouse queries and catalog introspection are unsupported: "
                    f"{unique_id} uses adapter.{method} at line {expression.lineno}. "
                    "Use a macro that generates SQL from its supplied arguments."
                )
        for dependency in resource.get("depends_on", {}).get("macros", []):
            try:
                pending.append((dependency, manifest["macros"][dependency]))
            except KeyError as exc:
                raise RuntimeError(f"Missing macro metadata for {dependency}") from exc
