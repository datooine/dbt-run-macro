import unittest

from dbt_run_macro.compatibility import validate_catalog_access


class CatalogCompatibilityTests(unittest.TestCase):
    def validate(self, source, macros=None, dependencies=()):
        model = {
            "unique_id": "model.generated.__invoke", "raw_code": source,
            "depends_on": {"macros": list(dependencies)},
        }
        validate_catalog_access({"macros": macros or {}}, model)

    def test_catalog_access_is_rejected_through_supported_jinja_spellings(self):
        sources = (
            "{{ adapter.get_columns_in_relation(relation) }}",
            "{{ adapter['get_relation'](database='p', schema='s', identifier='t') }}",
            "{% set warehouse = adapter %}{% set second = warehouse %}{{ second.list_schemas('p') }}",
            "{% set lookup = adapter.get_columns_in_relation %}{{ lookup(relation) }}",
            "{{ context['adapter'].get_relation(database='p', schema='s', identifier='t') }}",
            "{{ context.adapter.get_columns_in_relation(relation) }}",
            "{% set lookup = context.adapter.get_columns_in_relation %}",
            "{% set warehouse = context['adapter'] %}{{ warehouse['get_columns_in_relation'](relation) }}",
            "{{ (adapter | attr('get_columns_in_relation'))(relation) }}",
        )
        for source in sources:
            with self.subTest(source=source), self.assertRaisesRegex(RuntimeError, "unsupported"):
                self.validate(source)

    def test_dynamic_adapter_lookups_are_rejected_without_evaluating_them(self):
        for source in ("{{ adapter[method](relation) }}", "{{ (adapter | attr(method))(relation) }}"):
            with self.subTest(source=source), self.assertRaisesRegex(RuntimeError, "dynamic lookup"):
                self.validate(source)

    def test_provably_inactive_catalog_branches_are_allowed(self):
        self.validate("{% if false %}{{ adapter.get_columns_in_relation(relation) }}{% endif %}SELECT 1")
        self.validate(
            "{% if true %}SELECT 1{% elif true %}{{ adapter.get_relation() }}"
            "{% else %}{{ adapter.get_relation() }}{% endif %}"
        )

    def test_unknown_conditions_and_executed_condition_expressions_are_rejected(self):
        for condition in ("var('flag', false)", "'false'", "adapter.get_relation() and false"):
            with self.subTest(condition=condition), self.assertRaisesRegex(RuntimeError, "adapter.get_"):
                self.validate("{% if " + condition + " %}{{ adapter.get_columns_in_relation(relation) }}{% endif %}")

    def test_literal_macro_arguments_can_disable_optional_catalog_checks(self):
        macros = {
            "macro.package.optional": {
                "macro_sql": (
                    "{% macro optional(relation='events') %}"
                    "{% if var('check', false) and relation is not string %}"
                    "{{ adapter.get_columns_in_relation(relation) }}{% endif %}SELECT 1{% endmacro %}"
                ),
            },
        }
        for call in ("package.optional('events')", "package.optional(relation='events')", "package.optional()"):
            with self.subTest(call=call):
                self.validate("{{ " + call + " }}", macros, ["macro.package.optional"])
        for call in (
            "package.optional(var('relation'))",
            "package.optional(api.Relation.create(identifier='events'))",
            "package.optional(*values)", "package.optional(**values)",
        ):
            with self.subTest(call=call), self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
                self.validate("{{ " + call + " }}", macros, ["macro.package.optional"])

    def test_separate_macro_calls_do_not_reuse_incompatible_literal_bindings(self):
        macros = {
            "macro.package.optional": {
                "macro_sql": (
                    "{% macro optional(relation) %}{% if relation is not string %}"
                    "{{ adapter.get_columns_in_relation(relation) }}{% endif %}{% endmacro %}"
                ),
            },
        }
        with self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
            self.validate(
                "{{ package.optional(var('relation')) }}{{ package.optional('events') }}",
                macros, ["macro.package.optional"],
            )

    def test_rebound_macro_arguments_remain_unknown(self):
        rebindings = (
            "{% set relation = api.Relation.create(identifier='events') %}",
            "{% for relation in values %}{{ relation }}{% endfor %}",
            "{% set relation %}{{ unknown }}{% endset %}",
            "{% macro relation() %}value{% endmacro %}",
            "{% import 'helpers.sql' as relation %}",
            "{% from 'helpers.sql' import helper as relation %}",
        )
        for rebinding in rebindings:
            macros = {"macro.package.optional": {"macro_sql": (
                "{% macro optional(relation) %}" + rebinding + "{% if relation is not string %}"
                "{{ adapter.get_columns_in_relation(relation) }}{% endif %}{% endmacro %}"
            )}}
            with self.subTest(rebinding=rebinding), self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
                self.validate("{{ package.optional('events') }}", macros, ["macro.package.optional"])

    def test_arguments_propagate_through_dispatch_and_inactive_helpers(self):
        macros = {
            "macro.package.entry": {
                "macro_sql": (
                    "{% macro entry(relation) %}"
                    "{{ adapter.dispatch('optional', 'package')(relation=relation) }}{% endmacro %}"
                ),
                "depends_on": {"macros": ["macro.package.bigquery__optional"]},
            },
            "macro.package.bigquery__optional": {
                "macro_sql": (
                    "{% macro bigquery__optional(relation) %}{% if relation is not string %}"
                    "{{ package.catalog(relation) }}{% endif %}{% endmacro %}"
                ),
                "depends_on": {"macros": ["macro.package.catalog"]},
            },
            "macro.package.catalog": {
                "macro_sql": "{% macro catalog(relation) %}{{ adapter.get_columns_in_relation(relation) }}{% endmacro %}",
            },
        }
        self.validate("{{ package.entry('events') }}", macros, ["macro.package.entry"])
        with self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
            self.validate("{{ package.entry(var('relation')) }}", macros, ["macro.package.entry"])

    def test_an_indirect_call_cannot_inherit_a_separate_direct_calls_arguments(self):
        macros = {"macro.package.optional": {"macro_sql": (
            "{% macro optional(relation) %}{% if relation is not string %}"
            "{{ adapter.get_columns_in_relation(relation) }}{% endif %}{% endmacro %}"
        )}}
        with self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
            self.validate(
                "{% set f = package.optional %}{{ package.optional('events') }}{{ f(var('relation')) }}",
                macros, ["macro.package.optional"],
            )

    def test_jinja_boolean_operators_preserve_argument_operand_types(self):
        for expression, test in (("'first' or 'fallback'", "string"), ("none and 1", "none")):
            macros = {"macro.package.optional": {"macro_sql": (
                "{% macro optional(value) %}{% if value is " + test + " %}"
                "{{ adapter.get_relation() }}{% endif %}{% endmacro %}"
            )}}
            with self.subTest(expression=expression), self.assertRaisesRegex(RuntimeError, "get_relation"):
                self.validate("{{ package.optional(" + expression + ") }}", macros, ["macro.package.optional"])

    def test_nested_callable_parameters_shadow_outer_literal_arguments(self):
        bodies = (
            "{% macro inner(relation) %}{% if relation is not string %}"
            "{{ adapter.get_relation() }}{% endif %}{% endmacro %}{{ inner(unknown) }}",
            "{% call(relation) helper() %}{% if relation is not string %}"
            "{{ adapter.get_relation() }}{% endif %}{% endcall %}",
            "{% with relation=unknown %}{% if relation is not string %}"
            "{{ adapter.get_relation() }}{% endif %}{% endwith %}",
        )
        for body in bodies:
            macros = {"macro.package.outer": {"macro_sql": (
                "{% macro outer(relation) %}" + body + "{% endmacro %}"
            )}}
            with self.subTest(body=body), self.assertRaisesRegex(RuntimeError, "get_relation"):
                self.validate("{{ package.outer('events') }}", macros, ["macro.package.outer"])

    def test_nested_callable_shadowing_is_preserved_when_forwarding_arguments(self):
        macros = {
            "macro.package.outer": {
                "macro_sql": (
                    "{% macro outer(relation) %}{% macro inner(relation) %}"
                    "{{ package.optional(relation) }}{% endmacro %}{{ inner(unknown) }}{% endmacro %}"
                ),
                "depends_on": {"macros": ["macro.package.optional"]},
            },
            "macro.package.optional": {"macro_sql": (
                "{% macro optional(relation) %}{% if relation is not string %}"
                "{{ adapter.get_relation() }}{% endif %}{% endmacro %}"
            )},
        }
        with self.assertRaisesRegex(RuntimeError, "get_relation"):
            self.validate("{{ package.outer('events') }}", macros, ["macro.package.outer"])

    def test_dynamic_and_stored_macro_calls_do_not_reuse_safe_direct_bindings(self):
        macros = {
            "macro.package.optional": {"macro_sql": (
                "{% macro optional(relation) %}{% if relation is not string %}"
                "{{ adapter.get_columns_in_relation(relation) }}{% endif %}{% endmacro %}"
            )},
            "macro.package.default__optional": {"macro_sql": (
                "{% macro default__optional(relation) %}{% if relation is not string %}"
                "{{ adapter.get_columns_in_relation(relation) }}{% endif %}{% endmacro %}"
            )},
        }
        calls = (
            "{{ package.optional('events') }}{{ package[var('name')](unknown) }}",
            "{% if false %}{{ package.optional('events') }}{% endif %}{{ package[var('name')](unknown) }}",
            "{{ adapter.dispatch('optional', 'package')('events') }}"
            "{{ adapter.dispatch(var('name'), 'package')(unknown) }}",
            "{% set f = adapter.dispatch('optional', 'package') %}"
            "{{ adapter.dispatch('optional', 'package')('events') }}{{ f(unknown) }}",
            "{% set ns = package %}{{ package.optional('events') }}{{ ns.optional(unknown) }}",
            "{{ package.optional('events') }}{{ (package | attr(var('name')))(unknown) }}",
        )
        for source in calls:
            with self.subTest(source=source), self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
                self.validate(source, macros, list(macros))

    def test_call_blocks_do_not_use_the_default_for_an_injected_caller(self):
        macros = {"macro.package.optional": {"macro_sql": (
            "{% macro optional(caller=none) %}{% if caller is not none %}"
            "{{ adapter.get_relation() }}{% endif %}{% endmacro %}"
        )}}
        self.validate("{{ package.optional() }}", macros, list(macros))
        with self.assertRaisesRegex(RuntimeError, "get_relation"):
            self.validate("{% call package.optional() %}SELECT 1{% endcall %}", macros, list(macros))

    def test_transitive_catalog_dependency_is_reported_by_macro_name(self):
        macros = {
            "macro.package.entry": {
                "macro_sql": "{% macro entry() %}{{ helper() }}{% endmacro %}",
                "depends_on": {"macros": ["macro.package.helper"]},
            },
            "macro.package.helper": {
                "macro_sql": "{% macro helper() %}{{ adapter.get_columns_in_relation(relation) }}{% endmacro %}",
            },
        }
        with self.assertRaisesRegex(RuntimeError, r"macro\.package\.helper uses adapter\.get_columns_in_relation"):
            self.validate("{{ package.entry() }}", macros, ["macro.package.entry"])

    def test_adapter_passed_as_a_helper_argument_remains_unsupported(self):
        for parameter in ("a", "package"):
            macros = {
                "macro.package.helper": {
                    "macro_sql": (
                        "{% macro helper(" + parameter + ", relation) %}"
                        "{% set columns = " + parameter + ".get_columns_in_relation(relation) %}"
                        "SELECT 1{% endmacro %}"
                    ),
                },
            }
            with self.subTest(parameter=parameter):
                with self.assertRaisesRegex(RuntimeError, r"macro\.package\.helper uses adapter.get_columns_in_relation"):
                    self.validate("{{ package.helper(adapter, relation) }}", macros, ["macro.package.helper"])

    def test_package_macros_can_share_catalog_method_names(self):
        macros = {
            "macro.package.get_relation": {
                "macro_sql": "{% macro get_relation() %}SELECT 42 AS supplied_relation{% endmacro %}",
            },
        }
        self.validate("{{ package.get_relation() }}", macros, ["macro.package.get_relation"])

    def test_catalog_named_calls_on_other_receivers_are_conservatively_rejected(self):
        sources = (
            "{{ context['other_adapter'].get_relation() }}",
            "{{ warehouse['get_columns_in_relation'](relation) }}",
            "{{ (warehouse | attr('get_columns_in_relation'))(relation) }}",
        )
        for source in sources:
            with self.subTest(source=source), self.assertRaisesRegex(RuntimeError, "unsupported"):
                self.validate(source)

    def test_unrelated_macros_and_catalog_words_in_data_do_not_block_rendering(self):
        unused = {
            "macro.package.unused": {
                "macro_sql": "{% macro unused() %}{{ adapter.get_relation() }}{% endmacro %}",
            },
        }
        sources = (
            "{{ adapter.quote('get_columns_in_relation') }}",
            "{{ adapter.dispatch('pure_macro', 'package')() }}",
            "{{ api.Relation.create(database='p', schema='s', identifier='t') }}",
            "{% set data = {'get_relation': 'supplied value'} %}{{ data.get_relation }}",
            "{{ context['other_adapter'].get_relation }}",
            "{# {{ adapter.get_columns_in_relation(relation) }} #}SELECT 1",
            "{% raw %}{{ adapter.get_relation() }}{% endraw %}",
            "{{ '{{ adapter.get_relation() }}' }}",
        )
        for source in sources:
            with self.subTest(source=source):
                self.validate(source, unused)

    def test_pure_generic_test_macros_can_be_validated(self):
        macros = {
            "macro.package.test_supplied": {
                "macro_sql": "{% test supplied(model) %}SELECT 1 FROM {{ model }}{% endtest %}",
            },
        }
        self.validate("{{ package.test_supplied(relation) }}", macros, ["macro.package.test_supplied"])

    def test_catalog_access_inside_generic_test_macros_is_rejected(self):
        macros = {
            "macro.package.test_catalog": {
                "macro_sql": (
                    "{% test catalog(model) %}"
                    "{% set columns = adapter.get_columns_in_relation(model) %}"
                    "SELECT 1{% endtest %}"
                ),
            },
        }
        with self.assertRaisesRegex(RuntimeError, r"macro\.package\.test_catalog uses adapter.get_columns_in_relation"):
            self.validate("{{ package.test_catalog(relation) }}", macros, ["macro.package.test_catalog"])

    def test_materialization_bodies_are_checked_after_dbt_specific_headers(self):
        header = "{% materialization supplied, adapter='bigquery', supported_languages=['sql'] %}"
        self.validate(header + "SELECT 1{% endmaterialization %}")
        with self.assertRaisesRegex(RuntimeError, "adapter.get_columns_in_relation"):
            self.validate(header + "{{ adapter.get_columns_in_relation(this) }}{% endmaterialization %}")

    def test_pure_dependency_cycles_are_finite(self):
        macros = {
            "macro.package.first": {
                "macro_sql": "{% macro first() %}SELECT 1{% endmacro %}",
                "depends_on": {"macros": ["macro.package.second"]},
            },
            "macro.package.second": {
                "macro_sql": "{% macro second() %}SELECT 2{% endmacro %}",
                "depends_on": {"macros": ["macro.package.first"]},
            },
        }
        self.validate("{{ package.first() }}", macros, ["macro.package.first"])

    def test_missing_dependency_metadata_cannot_silently_skip_validation(self):
        with self.assertRaisesRegex(RuntimeError, "Missing macro metadata for macro.package.missing"):
            self.validate("{{ package.missing() }}", dependencies=["macro.package.missing"])
