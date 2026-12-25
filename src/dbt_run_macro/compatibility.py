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

UNKNOWN = object()


def _literal(expression, arguments):
    """Interpret only literals and simple predicates; never execute Jinja code."""
    if isinstance(expression, nodes.Const):
        return expression.value
    if isinstance(expression, nodes.Name):
        return arguments.get(expression.name, UNKNOWN)
    if isinstance(expression, nodes.Test) and expression.name in {"string", "none"}:
        value = _literal(expression.node, arguments)
        if value is not UNKNOWN:
            return isinstance(value, str) if expression.name == "string" else value is None
    if isinstance(expression, nodes.Not):
        value = _literal(expression.node, arguments)
        return not value if value is not UNKNOWN else UNKNOWN
    if isinstance(expression, (nodes.And, nodes.Or)):
        left = _literal(expression.left, arguments)
        # Jinja's and/or operators return operands, not boolean coercions.
        if left is not UNKNOWN:
            if isinstance(expression, nodes.And) and not left or isinstance(expression, nodes.Or) and left:
                return left
            return _literal(expression.right, arguments)
    return UNKNOWN


def _truth(expression, arguments):
    if isinstance(expression, (nodes.And, nodes.Or)):
        values = [_truth(expression.left, arguments), _truth(expression.right, arguments)]
        if isinstance(expression, nodes.And) and False in values:
            return False
        if isinstance(expression, nodes.Or) and True in values:
            return True
        if UNKNOWN not in values:
            return all(values) if isinstance(expression, nodes.And) else any(values)
    value = _literal(expression, arguments)
    return bool(value) if value is not UNKNOWN else UNKNOWN


def _active_nodes(tree, arguments, macro_depth=0):
    """Visit both unknown branches and omit only provably inactive bodies."""
    if isinstance(tree, nodes.CallBlock) or isinstance(tree, nodes.Macro) and macro_depth:
        shadowed = {argument.name for argument in tree.args}
        arguments = {name: value for name, value in arguments.items() if name not in shadowed}
    if isinstance(tree, nodes.With):
        shadowed = {target.name for target in tree.targets if isinstance(target, nodes.Name)}
        arguments = {name: value for name, value in arguments.items() if name not in shadowed}
    if isinstance(tree, nodes.For):
        arguments = {name: value for name, value in arguments.items() if name != "loop"}
    if isinstance(tree, nodes.Macro):
        macro_depth += 1
    yield tree, arguments
    if isinstance(tree, nodes.If):
        yield from _active_nodes(tree.test, arguments, macro_depth)
        value = _truth(tree.test, arguments)
        if value is UNKNOWN or value:
            for child in tree.body:
                yield from _active_nodes(child, arguments, macro_depth)
        if value is UNKNOWN or not value:
            # Jinja represents elif clauses separately from the final else.
            remaining = True
            for clause in tree.elif_:
                if remaining:
                    yield from _active_nodes(clause.test, arguments, macro_depth)
                    result = _truth(clause.test, arguments)
                    if result is UNKNOWN or result:
                        for child in clause.body:
                            yield from _active_nodes(child, arguments, macro_depth)
                    remaining = result is UNKNOWN or not result
            if remaining:
                for child in tree.else_:
                    yield from _active_nodes(child, arguments, macro_depth)
    else:
        for child in tree.iter_child_nodes():
            yield from _active_nodes(child, arguments, macro_depth)


def _call_targets(call, dependencies):
    """Resolve direct calls and dispatched implementations from dbt's graph."""
    target = call.node
    package = None
    name = None
    dispatch = False
    dynamic = False
    namespaces = {unique_id.split(".")[1] for unique_id in dependencies}
    if isinstance(target, nodes.Name):
        name = target.name
    elif isinstance(target, nodes.Getattr) and isinstance(target.node, nodes.Name):
        package = target.node.name if target.node.name in namespaces else None
        name = target.attr
    elif isinstance(target, nodes.Getitem):
        if isinstance(target.node, nodes.Name) and target.node.name in namespaces:
            package = target.node.name
        name = target.arg.value if isinstance(target.arg, nodes.Const) else None
        dynamic = not isinstance(name, str)
    elif isinstance(target, nodes.Filter) and target.name == "attr":
        if isinstance(target.node, nodes.Name) and target.node.name in namespaces:
            package = target.node.name
        argument = target.args[0] if target.args else None
        name = argument.value if isinstance(argument, nodes.Const) else None
        dynamic = not isinstance(name, str)
    elif (
        isinstance(target, nodes.Call) and isinstance(target.node, nodes.Getattr)
        and target.node.attr == "dispatch"
    ):
        # A dispatched implementation can come from an overridden package.
        # The manifest, rather than a guessed namespace, determines candidates.
        argument = target.args[0] if target.args else None
        name = argument.value if isinstance(argument, nodes.Const) else None
        dispatch, dynamic = True, not isinstance(name, str)
    if name is None and not dynamic:
        return []
    return [
        unique_id for unique_id in dependencies
        if (package is None or unique_id.split(".")[1] == package)
        and (
            dynamic or unique_id.split(".")[2] == name
            or dispatch and unique_id.split(".")[2].endswith("__" + name)
        )
    ]


def _bind_arguments(call, macro, arguments):
    names = [argument.name for argument in macro.args]
    defaults = dict(zip(names[len(names) - len(macro.defaults):], macro.defaults))
    bound = {name: _literal(defaults[name], {}) if name in defaults else UNKNOWN for name in names}
    if call.dyn_args is not None or call.dyn_kwargs is not None:
        return {name: UNKNOWN for name in names}
    bound.update({name: _literal(value, arguments) for name, value in zip(names, call.args)})
    bound.update({item.key: _literal(item.value, arguments) for item in call.kwargs if item.key in bound})
    return bound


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

    Literal arguments can establish that a catalog-check branch is inactive.
    Unknown expressions, including native dbt variables, remain conservative.
    This is a compatibility check, not an execution sandbox.
    """
    environment = Environment(extensions=[
        "jinja2.ext.do", "jinja2.ext.loopcontrols", DbtMacroBlocks,
    ])
    namespaces = {key.split(".")[1] for key in manifest.get("macros", {})}
    resources = {**manifest.get("macros", {}), model["unique_id"]: model}
    trees = {}
    signatures = {}
    for unique_id, resource in resources.items():
        source = resource.get("macro_sql", resource.get("raw_code", ""))
        # Only reachable resources need to parse successfully.
        trees[unique_id] = source
    pending = [(model["unique_id"], {})]
    visited = set()
    contexts = {}
    while pending:
        unique_id, arguments = pending.pop()
        if unique_id not in resources:
            raise RuntimeError(f"Missing macro metadata for {unique_id}")
        resource = resources[unique_id]
        tree = trees[unique_id]
        if isinstance(tree, str):
            try:
                tree = trees[unique_id] = environment.parse(tree)
            except TemplateSyntaxError as exc:
                raise RuntimeError(f"Cannot validate SQL-generating macro {unique_id}: {exc}") from exc
            signatures[unique_id] = next(tree.find_all(nodes.Macro), None)
        # Conservatively forget any formal that the body could rebind. This
        # avoids interpreting assignments, scopes, loop execution or mutation.
        rebound = {item.name for item in tree.find_all(nodes.Name) if item.ctx == "store"}
        rebound.update(macro.name for macro in tree.find_all(nodes.Macro))
        rebound.update(item.target for item in tree.find_all(nodes.Import))
        for item in tree.find_all(nodes.FromImport):
            rebound.update(name[1] if isinstance(name, tuple) else name for name in item.names)
        arguments = {name: UNKNOWN if name in rebound else value for name, value in arguments.items()}
        contexts[unique_id] = contexts.get(unique_id, 0) + 1
        if contexts[unique_id] > 32:
            arguments = {}  # Bound recursive/context growth with an unknown scan.
        identity = (unique_id, tuple(sorted(
            (name, type(value).__name__, repr(value)) for name, value in arguments.items()
            if value is not UNKNOWN
        )))
        if identity in visited:
            continue
        visited.add(identity)
        active_contexts = list(_active_nodes(tree, arguments))
        active = [expression for expression, _ in active_contexts]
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
        callees = {id(call.node) for call in active if isinstance(call, nodes.Call)}
        parameters = {argument.name for macro in tree.find_all(nodes.Macro) for argument in macro.args}
        for expression in active:
            if not isinstance(expression, (nodes.Getattr, nodes.Getitem, nodes.Filter)):
                continue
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
        dependencies = resource.get("depends_on", {}).get("macros", [])
        all_calls = list(tree.find_all(nodes.Call))
        caller_calls = {id(block.call) for block in tree.find_all(nodes.CallBlock)}
        direct = {target for call in all_calls for target in _call_targets(call, dependencies)}
        # Unknown/dynamic dependency references still receive a complete scan.
        # Storing a macro callable in a variable must not inherit bindings from
        # a separate direct call to that same macro.
        call_nodes = {id(call.node) for call in all_calls}
        indirect = set()
        for expression in tree.find_all((nodes.Name, nodes.Getattr, nodes.Getitem, nodes.Filter, nodes.Call)):
            if id(expression) not in call_nodes:
                indirect.update(_call_targets(nodes.Call(expression, [], [], None, None), dependencies))
        if any(
            isinstance(call, nodes.Call) and isinstance(call.node, nodes.Name)
            and call.node.name in rebound | parameters and not _call_targets(call, dependencies)
            for call in active
        ):
            indirect.update(dependencies)
        for dependency in dependencies:
            if dependency not in resources:
                raise RuntimeError(f"Missing macro metadata for {dependency}")
            if dependency not in direct or dependency in indirect:
                pending.append((dependency, {}))
        for call, call_arguments in active_contexts:
            if not isinstance(call, nodes.Call):
                continue
            for dependency in _call_targets(call, dependencies):
                target_tree = trees[dependency]
                if isinstance(target_tree, str):
                    try:
                        target_tree = trees[dependency] = environment.parse(target_tree)
                    except TemplateSyntaxError as exc:
                        raise RuntimeError(f"Cannot validate SQL-generating macro {dependency}: {exc}") from exc
                    signatures[dependency] = next(target_tree.find_all(nodes.Macro), None)
                signature = signatures[dependency]
                bound = _bind_arguments(call, signature, call_arguments) if signature is not None else {}
                if id(call) in caller_calls:
                    bound["caller"] = UNKNOWN
                pending.append((dependency, bound))
