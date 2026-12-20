import json
import unittest
from pathlib import Path

from support import FIXTURE, LOCAL_SOURCE, binding

from dbt_run_macro.adapters import bigquery_relation, get_adapter, runtime_versions
from dbt_run_macro.dependencies import parse_package
from dbt_run_macro.inputs import generate_macros, generate_model, validate


class InputTests(unittest.TestCase):
    def test_hub_shorthand_and_standard_dependency_entries(self):
        self.assertEqual(parse_package("dbt-labs/dbt_utils@1.3.0"), {
            "package": "dbt-labs/dbt_utils", "version": "1.3.0",
        })
        entry = {"git": "https://github.com/owner/project.git", "revision": "v1.2.3", "subdirectory": "dbt"}
        self.assertEqual(parse_package(entry), entry)
        self.assertEqual(parse_package(json.dumps(entry)), entry)
        self.assertEqual(parse_package({"local": str(FIXTURE)}), LOCAL_SOURCE)
        tarball = {"tarball": "https://example.test/pkg-1.0.0.tar.gz", "name": "pkg"}
        self.assertEqual(parse_package(json.dumps(tarball)), tarball)

    def test_invalid_sources(self):
        for value in (
            "", "owner/repo", "https://github.com/owner/repo.git@v1", "{}", "{broken",
            '{"package":"a/b"}', '{"git":"url"}', '{"local":"/does-not-exist"}',
            '{"git":"url","revision":"v1","package":"a/b","version":"1"}',
            '{"tarball":"url"}', None, [], {},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_package(value)

    def test_bindings_normalize_names_aliases_and_package_sources(self):
        macros, context = validate("SELECT {{ ratio(1, 2) }}", [
            binding("safe_ratio", alias="ratio"),
            {"name": "star", "package": "dbt-labs/dbt_utils@1.3.0"},
        ], "bigquery", None)
        self.assertEqual(macros, [
            {"name": "safe_ratio", "alias": "ratio", "package": LOCAL_SOURCE},
            {"name": "star", "alias": "star", "package": {"package": "dbt-labs/dbt_utils", "version": "1.3.0"}},
        ])
        self.assertEqual(context, {})
        self.assertEqual(validate("SELECT 1", [], "bigquery", None), ([], {}))

    def test_relation_parsing_and_quoting(self):
        for value in ("my-project.raw.events", "`my-project.raw.events`", "my-project.raw.events$20260101"):
            parts = bigquery_relation(value)
            self.assertEqual(parts[:2], ("my-project", "raw"))
        for value in ("raw.events", "`p`.`raw`.`events`", "p.raw.some.table", "p.raw.`table`", "`p.raw.table", "p.raw.a b"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "project.dataset.table"):
                bigquery_relation(value)

    def test_recursive_context_validation_preserves_arbitrary_json_keys(self):
        value = {"not-an-identifier": [None, True, 2, 3.5, {"ordinary": ["x", {"$relation": "p.s.t"}]}]}
        _, normalized = validate("SELECT 1", [], "bigquery", value)
        self.assertIs(normalized, value)
        bad = [
            [], {"a": {"$cte": ""}}, {"a": {"$relation": 1}},
            {"a": {"$cte": "SELECT 1", "extra": True}},
            {"a": {"$cte": "SELECT 1", "$relation": "p.s.t"}},
            {"a": float("nan")}, {"a": (1, 2)}, {"a": {1: "x"}},
        ]
        circular = []
        circular.append(circular)
        bad.append({"a": circular})
        for value in bad:
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                validate("SELECT 1", [], "bigquery", value)

    def test_native_integer_boundaries_and_booleans_are_valid(self):
        values = {"values": [-(2**63), 2**63 - 1, 2**63, 2**64 - 1, True, False]}
        _, normalized = validate("SELECT 1", [], "bigquery", values)
        self.assertIs(normalized, values)

    def test_integer_overflow_is_rejected_with_its_recursive_context_path(self):
        cases = (
            ({"value": 2**64}, "context.value"),
            ({"rows": [None, {"value": -(2**63) - 1}]}, "context.rows[1].value"),
            ({"nested": {"rows": [{"value": 10**30}]}}, "context.nested.rows[0].value"),
        )
        for context, path in cases:
            with self.subTest(path=path):
                with self.assertRaises(ValueError) as error:
                    validate("SELECT 1", [], "bigquery", context)
                self.assertIn(path, str(error.exception))

    def test_invalid_bindings_and_alias_collisions(self):
        invalid = [None, {}, ["safe_ratio"], [{}], [{"name": "safe_ratio"}]]
        invalid.extend([[binding(name)] for name in ("pkg.macro", "macro()", "macro;", "", None)])
        invalid.extend([[binding("safe_ratio", alias=alias)] for alias in (
            "not-valid", "data", "input_ctes", "adapter", "range", "__dbt_run_macro_alias",
            "default__anything", "bigquery__count_rows", "true", "false", "none", "True", "False", "None", "not",
        )])
        invalid.append([binding("no_args", alias="same"), binding("named", alias="same")])
        for macros in invalid:
            with self.subTest(macros=macros), self.assertRaises(ValueError):
                validate("SELECT 1", macros, "bigquery", None)

    def test_invalid_adapters_and_templates(self):
        with self.assertRaises(ValueError):
            get_adapter("postgres")
        with self.assertRaises(ValueError):
            runtime_versions("postgres")
        for template in (None, 42, Path("model.sql"), "{% if %}"):
            with self.subTest(template=template), self.assertRaises(ValueError):
                validate(template, [], "bigquery", None)

    def test_ctes_require_an_active_input_ctes_call(self):
        context = {"relation": {"$cte": "SELECT 1"}}
        for template in (
            "SELECT 1", "{# {{ input_ctes() }} #}SELECT 1",
            "{% raw %}{{ input_ctes() }}{% endraw %}",
            "{{ 'input_ctes()' }}", "{{ obj.input_ctes() }}",
        ):
            with self.subTest(template=template), self.assertRaisesRegex(ValueError, "input_ctes"):
                validate(template, [], "bigquery", context)
        _, normalized = validate("WITH {{- input_ctes ( ) -}} SELECT 1", [], "bigquery", context)
        self.assertIs(normalized, context)

    def test_generated_model_preserves_full_template_and_has_no_query_wrapper(self):
        context = {"left": {"$cte": "SELECT 1"}, "right": {"$cte": "SELECT 2"}}
        template = "WITH {{ input_ctes() }} SELECT * FROM {{ data.left }} UNION ALL SELECT * FROM {{ data.right }}"
        first = generate_model(template, "bigquery", context)
        self.assertEqual(first, generate_model(template, "bigquery", context))
        self.assertTrue(first.endswith(template))
        self.assertNotIn("_result AS", first)
        helpers = generate_macros([
            {**binding("safe_ratio", alias="ratio"), "namespace": "fixture_macros"},
        ], template=template, adapter="bigquery", context=context)
        self.assertIn("fixture_macros.safe_ratio", helpers)
        self.assertIn("input_ctes", helpers)
