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

    def test_conditional_catalog_access_remains_unsupported(self):
        with self.assertRaisesRegex(RuntimeError, "get_columns_in_relation"):
            self.validate("{% if false %}{{ adapter.get_columns_in_relation(relation) }}{% endif %}SELECT 1")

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
