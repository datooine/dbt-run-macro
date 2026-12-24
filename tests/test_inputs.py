import json
import unittest
from pathlib import Path

from support import FIXTURE, LOCAL_SOURCE

from dbt_run_macro.adapters import get_adapter, runtime_versions
from dbt_run_macro.dependencies import parse_package
from dbt_run_macro.inputs import validate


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
        self.assertEqual(parse_package(tarball), tarball)

    def test_invalid_sources(self):
        for value in (
            "", "owner/repo", "https://github.com/owner/repo.git@v1", "{}", "{broken",
            '{"package":"a/b"}', '{"git":"url"}', '{"local":"/does-not-exist"}',
            '{"git":"url","revision":"v1","package":"a/b","version":"1"}',
            '{"tarball":"url"}', None, [], {},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_package(value)

    def test_packages_are_normalized_and_deduplicated_in_first_seen_order(self):
        packages, variables = validate("SELECT 1", [
            LOCAL_SOURCE, "dbt-labs/dbt_utils@1.3.0", {"local": str(FIXTURE)},
            {"version": "1.3.0", "package": "dbt-labs/dbt_utils"},
        ], "bigquery", None)
        self.assertEqual(packages, [LOCAL_SOURCE, {"package": "dbt-labs/dbt_utils", "version": "1.3.0"}])
        self.assertEqual(variables, {})
        self.assertEqual(validate("SELECT 1", [], "bigquery", None), ([], {}))

    def test_vars_preserve_nested_json_values_and_arbitrary_string_keys(self):
        values = {"not-an-identifier": [None, True, False, 2, 3.5, {"ordinary": ["España 😀", {"value": "yes"}]}]}
        _, normalized = validate("SELECT 1", [], "bigquery", values)
        self.assertEqual(normalized, values)
        invalid = [[], "{value: 1}", {"a": float("nan")}, {"a": float("inf")}, {"a": (1, 2)}, {"a": {1: "x"}}]
        circular = []
        circular.append(circular)
        invalid.append({"a": circular})
        for value in invalid:
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                validate("SELECT 1", [], "bigquery", value)

    def test_native_integer_boundaries_and_booleans_are_valid(self):
        values = {"values": [-(2**63), 2**63 - 1, 2**63, 2**64 - 1, True, False]}
        _, normalized = validate("SELECT 1", [], "bigquery", values)
        self.assertEqual(normalized, values)

    def test_integer_overflow_is_rejected_with_its_recursive_vars_path(self):
        cases = (
            ({"value": 2**64}, "vars.value"),
            ({"rows": [None, {"value": -(2**63) - 1}]}, "vars.rows[1].value"),
            ({"nested": {"rows": [{"value": 10**30}]}}, "vars.nested.rows[0].value"),
        )
        for variables, path in cases:
            with self.subTest(path=path):
                with self.assertRaises(ValueError) as error:
                    validate("SELECT 1", [], "bigquery", variables)
                self.assertIn(path, str(error.exception))

    def test_marker_shaped_dictionaries_are_ordinary_vars(self):
        values = {
            "payload": {"$cte": "", "$relation": None, "extra": [True, {"$relation": 42}]},
            "other": {"$cte": "SELECT 1"},
        }
        _, normalized = validate("SELECT {{ tojson(var('payload')) }}", [], "bigquery", values)
        self.assertEqual(normalized, values)

    def test_invalid_package_containers_and_nonstandard_entries(self):
        for packages in (None, {}, "owner/package@1.0.0", (), ["macro_name"], [{"local": str(FIXTURE), "unexpected": True}]):
            with self.subTest(packages=packages), self.assertRaises(ValueError):
                validate("SELECT 1", packages, "bigquery", None)

    def test_invalid_adapters_and_templates(self):
        with self.assertRaises(ValueError):
            get_adapter("postgres")
        with self.assertRaises(ValueError):
            runtime_versions("postgres")
        for template in (None, 42, Path("model.sql"), "", "  ", "{% if %}"):
            with self.subTest(template=template), self.assertRaises(ValueError):
                validate(template, [], "bigquery", None)

    def test_validation_accepts_native_jinja_and_sql_ctes_without_generating_helpers(self):
        template = (
            "{# a comment #}{% raw %}-- {{ uninterpreted() }}\n{% endraw %}"
            "{% set relation = api.Relation.create(database='p', schema='s', identifier='t') %}"
            "WITH events AS (SELECT 1 AS n) SELECT {{ var('amount', 1) }} FROM {{ relation }}"
        )
        self.assertEqual(validate(template, [LOCAL_SOURCE], "bigquery", {"amount": 2}), ([LOCAL_SOURCE], {"amount": 2}))
