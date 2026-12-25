import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from support import LOCAL_SOURCE, SECOND_SOURCE, git_package, offline_environment

from dbt_run_macro import render as render_template
from dbt_run_macro.api import _render


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="dbt-run-macro-tests-")
        cls.root = Path(cls.temporary.name).resolve()
        cls.git_source = git_package(cls.root, tag="fixture-v1")
        cls.git_subdirectory = git_package(cls.root, subdirectory="dbt", checkout_name="git-subdirectory")
        cls.environment = patch.dict(os.environ, offline_environment(cls.root))
        cls.environment.start()

    @classmethod
    def tearDownClass(cls):
        cls.environment.stop()
        cls.temporary.cleanup()

    def tearDown(self):
        attempts = self.root / "offline-attempts.txt"
        self.assertFalse(attempts.exists(), attempts.read_text() if attempts.exists() else "")

    def render(self, template, packages=None, *, vars=None, **controls):
        diagnostics = io.StringIO()
        output = io.StringIO()
        renderer = _render if controls else render_template
        with contextlib.redirect_stderr(diagnostics), contextlib.redirect_stdout(output):
            sql = renderer(template, [LOCAL_SOURCE] if packages is None else packages, "bigquery", vars=vars, **controls)
        self.assertEqual(output.getvalue(), "")
        return sql, diagnostics.getvalue()

    def cli(self, template="{{ fixture_macros.no_args() }}", packages=None, *, vars=None, raw_vars=None, options=(), filename=None):
        number = getattr(self, "cli_number", 0) + 1
        self.cli_number = number
        stem = f"{self._testMethodName}-{number}"
        model = self.root / (filename or f"{stem}.sql")
        model.write_bytes(template.encode("utf-8"))
        command = [sys.executable, "-m", "dbt_run_macro", str(model), "--adapter", "bigquery"]
        entries = [LOCAL_SOURCE] if packages is None else packages
        if entries:
            command.extend(["--packages", *(json.dumps(entry) if isinstance(entry, dict) else entry for entry in entries)])
        if raw_vars is not None:
            command.extend(["--vars", raw_vars])
        elif vars is not None:
            command.extend(["--vars", json.dumps(vars)])
        return subprocess.run(
            [*command, *options], capture_output=True, encoding="utf-8", check=False,
        )

    def kept_project(self, diagnostics):
        path = Path(re.search(r"Kept dbt project: (.+)", diagnostics).group(1))
        self.addCleanup(shutil.rmtree, path)
        return path

    def test_full_sql_without_packages_and_native_var_defaults(self):
        sql, _ = self.render("SELECT {{ var('amount', 7) }} AS n, {{ tojson(var('label', 'fallback')) }} AS label", [])
        self.assertEqual(sql.strip(), 'SELECT 7 AS n, "fallback" AS label')
        sql, _ = self.render("SELECT {{ var('amount') }} AS n", [], vars={"amount": 11})
        self.assertEqual(sql.strip(), "SELECT 11 AS n")

    def test_native_relation_and_package_namespace(self):
        sql, _ = self.render(
            "{% set relation = api.Relation.create(database=var('project'), schema=var('dataset'), identifier=var('table')) %}"
            "{{ fixture_macros.physical_relation(relation) }}",
            vars={"project": "my-project", "dataset": "raw", "table": "events"},
        )
        self.assertEqual(sql.strip(), "SELECT COUNT(*) AS n FROM `my-project`.`raw`.`events`")

    def test_ordinary_sql_ctes_are_not_wrapped_or_renamed(self):
        sql, _ = self.render(
            "WITH left_input AS (SELECT 1 AS x), right_input AS (SELECT 2 AS x) "
            "{{ fixture_macros.compare('left_input', 'right_input') }}",
        )
        self.assertIn("WITH left_input AS (SELECT 1 AS x), right_input AS (SELECT 2 AS x)", sql)
        self.assertIn("FROM left_input", sql)
        self.assertIn("FROM right_input", sql)
        self.assertNotIn("__dbt_run_macro_", sql)
        self.assertRegex(sql, r"FROM right_input\s*$")

    def test_query_and_expression_macros_reuse_one_ordinary_cte(self):
        sql, _ = self.render(
            "WITH events AS (SELECT 1 AS event_id), first AS ({{ fixture_macros.count_events('events') }}), "
            "second AS ({{ fixture_macros.count_events('events') }}) "
            "SELECT {{ fixture_macros.safe_ratio('first.n', 'second.n') }} AS ratio FROM first CROSS JOIN second",
        )
        self.assertEqual(sql.count("SELECT 1 AS event_id"), 1)
        self.assertEqual(sql.count("FROM events"), 2)
        self.assertIn("SAFE_DIVIDE(first.n, second.n)", sql)

    def test_expression_and_column_templates_preserve_scope(self):
        sql, _ = self.render(
            "{% set table = 'raw.orders' %}SELECT {{ fixture_macros.safe_ratio(var('a'), var('b')) | trim }} AS ratio FROM {{ table }}",
            vars={"a": "revenue", "b": "cost"},
        )
        self.assertEqual(sql.strip(), "SELECT SAFE_DIVIDE(revenue, cost) AS ratio FROM raw.orders")
        sql, _ = self.render(
            "{% for n in [1, 2] %}SELECT {{ fixture_macros.columns(var('names')) }} FROM table_{{ n }};{% endfor %}",
            vars={"names": ["id", "name"]},
        )
        self.assertEqual(sql.strip(), "SELECT id, name FROM table_1;SELECT id, name FROM table_2;")

    def test_repeated_qualified_calls_have_distinct_arguments_and_defaults(self):
        sql, _ = self.render(
            "{{ fixture_macros.named() | trim }} UNION ALL {{ fixture_macros.named('custom', false) | trim }} "
            "UNION ALL {{ fixture_macros.named(var('last'), enabled=true) | trim }}",
            vars={"last": "third"},
        )
        self.assertIn('"default" AS value, TRUE AS enabled', sql)
        self.assertIn('"custom" AS value, FALSE AS enabled', sql)
        self.assertIn('"third" AS value, TRUE AS enabled', sql)

    def test_native_list_and_dict_returns_support_nesting_and_loops(self):
        sql, _ = self.render(
            "{% set record = fixture_macros.native_record('native') %}"
            "{% for n in fixture_macros.native_values(2, 5) %}"
            "SELECT {{ fixture_macros.safe_ratio(n, 2) }} AS ratio, '{{ record.value }}' AS label"
            "{% if not loop.last %} UNION ALL {% endif %}{% endfor %}",
        )
        for number in (2, 3, 4):
            self.assertIn(f"SAFE_DIVIDE({number}, 2)", sql)
        self.assertEqual(sql.count("'native' AS label"), 3)
        sql, _ = self.render("{{ fixture_macros.json_values(fixture_macros.native_record(var('value'))) }}", vars={"value": "nested"})
        self.assertEqual(json.loads(sql), {"value": "nested", "enabled": True})

    def test_native_call_blocks(self):
        sql, _ = self.render(
            "{% call fixture_macros.caller_select('outer') %}{{ var('value') }}{% endcall %}", vars={"value": 7},
        )
        self.assertEqual(sql.strip(), "SELECT 'outer' AS label, 7 AS value")

    def test_nested_vars_types_and_strings_are_preserved_without_jinja_evaluation(self):
        values = {
            "not-an-identifier": [None, True, False, 3, 2.5, {"ordinary": "yes"}],
            "text": "'\"\\\n{{ exceptions.raise_compiler_error('injected') }}", "unicode": "España 😀",
        }
        sql, _ = self.render("{{ fixture_macros.json_values(var('payload')) }}", vars={"payload": values})
        self.assertEqual(json.loads(sql), values)

    def test_integer_boundaries_round_trip_without_float_conversion(self):
        values = {
            "minimum": -(2**63), "signed_maximum": 2**63 - 1,
            "unsigned_minimum": 2**63, "maximum": 2**64 - 1, "booleans": [True, False],
        }
        sql, _ = self.render("{{ fixture_macros.json_values(var('payload')) }}", vars={"payload": values})
        payload = json.loads(sql)
        self.assertEqual(payload, values)
        for name in ("minimum", "signed_maximum", "unsigned_minimum", "maximum"):
            self.assertIs(type(payload[name]), int)
        self.assertIs(payload["booleans"][0], True)
        self.assertIs(payload["booleans"][1], False)

    def test_cli_yaml_integer_overflow_is_a_validation_error_without_sql(self):
        result = self.cli("SELECT 1", raw_vars="{value: 18446744073709551616}")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("vars", result.stderr.lower())

    def test_marker_shaped_vars_are_literal_dictionaries(self):
        values = {"$relation": "not a relation", "$cte": "", "extra": [{"$relation": 42}, {"$cte": "SELECT 1"}]}
        sql, _ = self.render("{{ fixture_macros.json_values(var('payload')) }}", vars={"payload": values})
        self.assertEqual(json.loads(sql), values)

    def test_package_internal_vars_support_defaults_and_overrides(self):
        sql, _ = self.render("{{ fixture_macros.configured_values() }}")
        self.assertEqual(json.loads(sql), {"flag": False, "value": "package-default"})
        sql, _ = self.render("{{ fixture_macros.configured_values() }}", vars={"fixture_flag": True, "fixture_value": "from-sdk"})
        self.assertEqual(json.loads(sql), {"flag": True, "value": "from-sdk"})

    def test_missing_required_var_is_a_compilation_error_without_sql(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, "required_value"):
                render_template("SELECT {{ var('required_value') }} AS value", [], "bigquery")
        self.assertEqual(output.getvalue(), "")

    def test_no_arguments_defaults_and_dispatch(self):
        sql, _ = self.render("{{ fixture_macros.no_args() }}")
        self.assertEqual(sql.strip(), "SELECT 42 AS answer")
        sql, _ = self.render("{{ fixture_macros.named() }}")
        self.assertIn('"default" AS value, TRUE AS enabled', sql)
        sql, _ = self.render(
            "{{ fixture_macros.dispatched(api.Relation.create(database='p', schema='s', identifier='t')) }}",
        )
        self.assertIn("'bigquery' AS flavor FROM `p`.`s`.`t`", sql)

    def test_generic_test_macro_renders_sql_from_a_native_relation(self):
        sql, _ = self.render("{{ fixture_macros.test_supplied(api.Relation.create(database='p', schema='s', identifier='t')) }}")
        self.assertEqual(sql.strip(), "SELECT 1 FROM `p`.`s`.`t`")

    def test_pure_package_macro_can_share_a_catalog_method_name(self):
        sql, _ = self.render("{{ fixture_macros.get_relation() }}")
        self.assertEqual(sql.strip(), "SELECT 42 AS supplied_relation")

    def test_multiple_packages_expose_identical_macro_names_under_native_namespaces(self):
        sql, _ = self.render(
            "{{ fixture_macros.no_args() | trim }} UNION ALL {{ other_macros.no_args() | trim }}",
            [LOCAL_SOURCE, SECOND_SOURCE],
        )
        self.assertEqual(sql.strip(), "SELECT 42 AS answer UNION ALL SELECT 7 AS other_answer")

    def test_git_subdirectory_uses_installed_namespace_instead_of_directory_name(self):
        sql, _ = self.render("{{ fixture_macros.no_args() }}", [self.git_subdirectory])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer")

    def test_comments_raw_blocks_and_quoted_macro_names_are_not_calls(self):
        template = (
            "{# {{ fixture_macros.missing_macro() }} #}{% raw %}-- {{ fixture_macros.missing_macro() }}\n{% endraw %}"
            "{{ fixture_macros.no_args() }}\n-- {{ 'fixture_macros.missing_macro()' }}"
        )
        sql, _ = self.render(template)
        self.assertEqual(sql.strip(), "-- {{ fixture_macros.missing_macro() }}\nSELECT 42 AS answer\n-- fixture_macros.missing_macro()")

    def test_cli_output_and_error_contract(self):
        success = self.cli("{{ fixture_macros.noisy() }}")
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertEqual(success.stdout.strip(), "SELECT 1 AS n")
        self.assertTrue(success.stdout.endswith("\n"))
        self.assertIn("fixture log", success.stderr)
        self.assertIn("fixture print", success.stderr)
        for template in ("{{ fixture_macros.missing_macro() }}", "SELECT {{ var('required_value') }}"):
            failed = self.cli(template)
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertEqual(failed.stdout, "")
        for packages in ([{}], ["[]"]):
            failed = self.cli("SELECT 1", packages)
            self.assertEqual(failed.returncode, 2, failed.stderr)
            self.assertEqual(failed.stdout, "")
        failed = self.cli("{% if %}")
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertEqual(failed.stdout, "")

    def test_cli_packages_can_be_omitted_for_plain_sql(self):
        result = self.cli("SELECT {{ var('amount', 7) }} AS n", [])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SELECT 7 AS n")

    def test_cli_inline_packages_mix_native_json_and_tagged_git_sources(self):
        result = self.cli(
            "{{ other_macros.no_args() | trim }} UNION ALL {{ fixture_macros.no_args() | trim }}",
            [SECOND_SOURCE, f"git+{self.git_source['git']}@fixture-v1"],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SELECT 7 AS other_answer UNION ALL SELECT 42 AS answer")

    def test_cli_repeated_package_flags_extend_and_deduplicate_entries(self):
        result = self.cli(
            "{{ fixture_macros.no_args() | trim }} UNION ALL {{ other_macros.no_args() | trim }}",
            [LOCAL_SOURCE], options=("--packages", json.dumps(SECOND_SOURCE), json.dumps(LOCAL_SOURCE)),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SELECT 42 AS answer UNION ALL SELECT 7 AS other_answer")

    def test_cli_package_json_files_are_not_implicitly_read(self):
        manifest = self.root / "packages.json"
        manifest.write_text(json.dumps([LOCAL_SOURCE]), encoding="utf-8")
        result = self.cli(packages=[], options=("--packages", str(manifest)))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("package", result.stderr.lower())

    def test_cli_native_yaml_and_json_vars_reach_package_macros(self):
        for variables in (
            {"raw_vars": "{fixture_flag: true, fixture_value: from-yaml}"},
            {"vars": {"fixture_flag": True, "fixture_value": "from-json"}},
        ):
            result = self.cli("{{ fixture_macros.configured_values() }}", **variables)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertIs(payload["flag"], True)
            self.assertIn(payload["value"], ("from-yaml", "from-json"))
        result = self.cli(
            "{{ fixture_macros.json_values(var('payload')) }}",
            raw_vars="{payload: {nested: [null, true, false, 3, 2.5], text: 'España {{ untouched }}'}}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"nested": [None, True, False, 3, 2.5], "text": "España {{ untouched }}"})

    def test_cli_vars_follow_native_yaml_scalar_and_mapping_key_semantics(self):
        result = self.cli(
            "{{ fixture_macros.json_values(var('payload')) }}",
            raw_vars=(
                "{payload: {date: 2020-01-02, timestamp: 2020-01-02T03:04:05Z, "
                "yes_word: yes, on_word: on, leading: 0123, upper: TRUE, empty: null, "
                "123: numeric-key, true: bool-key}}"
            ),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "date": "2020-01-02", "timestamp": "2020-01-02T03:04:05Z",
            "yes_word": "yes", "on_word": "on", "leading": "0123", "upper": True,
            "empty": None, "123": "numeric-key", "true": "bool-key",
        })

    def test_cli_invalid_vars_and_inline_package_entries_are_validation_errors(self):
        for options in (
            ("--packages", "{"), ("--packages", "[]"), ("--packages",),
            ("--vars", "{"), ("--vars", "[]"), ("--vars", "null"), ("--vars", "scalar"),
        ):
            with self.subTest(options=options):
                result = self.cli(options=options)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_cli_invalid_package_sources_and_conflicting_revisions_emit_no_sql(self):
        cases = (
            ([{"git": self.git_source["git"]}], "revision"),
            ([self.git_source, {**self.git_source, "revision": "different-revision"}], "conflicting"),
        )
        for packages, diagnostic in cases:
            with self.subTest(packages=packages):
                result = self.cli("SELECT 1", packages)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(diagnostic, result.stderr.lower())

    def test_cli_template_file_and_dry_run(self):
        result = self.cli(
            "SELECT {{ fixture_macros.safe_ratio(var('a'), var('b')) }} AS ratio",
            vars={"a": "a", "b": "b"}, filename="model-without-extension",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SELECT SAFE_DIVIDE(a, b) AS ratio")
        result = self.cli("{{ fixture_macros.missing_macro() }}", options=("--dry-run", "--keep-project"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        path = self.kept_project(result.stderr)
        self.assertTrue((path / "models" / "__render.sql").is_file())
        self.assertFalse((path / "target" / "manifest.json").exists())

    def test_retained_sdk_and_cli_projects_preserve_template_bytes_exactly(self):
        template = "-- España 😀\r\n{% set value = var('label', 'literal') %}\r\nSELECT {{ tojson(value) }} AS label\r\n-- final\r\n"
        sql, diagnostics = self.render(template, [], vars={"label": "sdk"}, dry_run=True, keep_project=True)
        self.assertEqual(sql, "")
        sdk_project = self.kept_project(diagnostics)
        self.assertEqual((sdk_project / "models" / "__render.sql").read_bytes(), template.encode("utf-8"))
        result = self.cli(template, [], vars={"label": "cli"}, options=("--dry-run", "--keep-project"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        cli_project = self.kept_project(result.stderr)
        self.assertEqual((cli_project / "models" / "__render.sql").read_bytes(), template.encode("utf-8"))

    def test_warehouse_macros_fail_without_network_or_credentials(self):
        for macro, arguments in (("warehouse_query", ""), ("warehouse_catalog", "api.Relation.create(database='p', schema='s', identifier='t')")):
            with self.subTest(macro=macro), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "unsupported"):
                    render_template("{{ fixture_macros." + macro + "(" + arguments + ") }}", [LOCAL_SOURCE], "bigquery")

    def test_catalog_access_through_helpers_dispatch_and_adapter_aliases_fails(self):
        cases = (
            ("warehouse_via_helper", "warehouse_catalog"),
            ("warehouse_via_parameter", "catalog_from_parameter"),
            ("warehouse_via_dispatch", "bigquery__warehouse_columns"),
            ("warehouse_via_alias", "warehouse_via_alias"),
        )
        for macro, origin in cases:
            with self.subTest(macro=macro), contextlib.redirect_stderr(io.StringIO()):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    with self.assertRaisesRegex(RuntimeError, f"{origin} uses adapter.get_columns_in_relation"):
                        render_template(
                            "{{ fixture_macros." + macro + "(api.Relation.create(database='p', schema='s', identifier='t')) }}",
                            [LOCAL_SOURCE], "bigquery",
                        )
                self.assertEqual(output.getvalue(), "")

    def test_optional_catalog_guard_accepts_literal_ctes_with_default_or_enabled_flag(self):
        template = "WITH events AS (SELECT 1 AS event_id) {{ fixture_macros.optional_catalog('events') }}"
        for variables in (None, {"fixture_check_catalog": True}):
            with self.subTest(vars=variables):
                sql, _ = self.render(template, vars=variables)
                self.assertIn("WITH events AS (SELECT 1 AS event_id)", sql)
                self.assertRegex(sql, r"SELECT COUNT\(\*\) AS n FROM events\s*$")

    def test_optional_catalog_literal_cte_propagates_through_helpers_and_dispatch(self):
        for macro in ("optional_catalog_helper", "optional_catalog_dispatched"):
            with self.subTest(macro=macro):
                sql, _ = self.render(
                    "WITH events AS (SELECT 1 AS event_id) {{ fixture_macros." + macro + "('events') }}",
                    vars={"fixture_check_catalog": True},
                )
                self.assertRegex(sql, r"SELECT COUNT\(\*\) AS n FROM events\s*$")

    def test_optional_catalog_enabled_for_a_native_relation_is_unsupported_without_sql(self):
        template = "{{ fixture_macros.optional_catalog(api.Relation.create(database='p', schema='s', identifier='t')) }}"
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, "optional_catalog uses adapter.get_columns_in_relation"):
                render_template(template, [LOCAL_SOURCE], "bigquery", vars={"fixture_check_catalog": True})
        self.assertEqual(output.getvalue(), "")

    def test_optional_catalog_unknown_argument_is_conservatively_unsupported(self):
        template = "WITH events AS (SELECT 1) {{ fixture_macros.optional_catalog(var('relation')) }}"
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, "optional_catalog uses adapter.get_columns_in_relation"):
                render_template(template, [LOCAL_SOURCE], "bigquery", vars={"relation": "events", "fixture_check_catalog": False})
        self.assertEqual(output.getvalue(), "")

    def test_catalog_access_in_the_template_fails(self):
        template = (
            "{% set relation = api.Relation.create(database='p', schema='s', identifier='t') %}"
            "{% set ignored = adapter.get_columns_in_relation(relation) %}{{ fixture_macros.no_args() }}"
        )
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, r"model\..*__render uses adapter.get_columns_in_relation"):
                render_template(template, [LOCAL_SOURCE], "bigquery")
        self.assertEqual(output.getvalue(), "")

    def test_cli_catalog_failure_does_not_emit_compiled_sql(self):
        result = self.cli("{{ fixture_macros.warehouse_catalog(api.Relation.create(database='p', schema='s', identifier='t')) }}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("catalog introspection are unsupported", result.stderr)
        self.assertIn("warehouse_catalog", result.stderr)

    def test_catalog_names_in_vars_comments_and_raw_blocks_remain_data(self):
        values = {"get_relation": "adapter.get_columns_in_relation", "jinja": "{{ adapter.get_relation() }}"}
        sql, _ = self.render("{{ fixture_macros.json_values(var('payload')) }}", vars={"payload": values})
        self.assertEqual(json.loads(sql), values)
        template = (
            "{# {{ adapter.get_relation() }} #}"
            "{% raw %}-- {{ adapter.get_columns_in_relation(relation) }}\n{% endraw %}"
            "{% set supplied = {'get_relation': 'supplied value'} %}"
            "{{ fixture_macros.no_args() }}\n-- {{ supplied.get_relation }}"
        )
        sql, _ = self.render(template)
        self.assertIn("SELECT 42 AS answer", sql)
        self.assertIn("-- {{ adapter.get_columns_in_relation(relation) }}", sql)
        self.assertIn("-- supplied value", sql)

    def test_cache_reuse_with_the_same_vars_survives_template_and_macro_argument_changes(self):
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(self.root / "reuse-cache")}):
            variables = {"prefix": ""}
            cold, logs = self.render("{{ fixture_macros.named(var('prefix') ~ 'cold') }}", [self.git_source], vars=variables)
            self.assertNotIn("Using cached dbt dependencies", logs)
            origin = self.root / "git-fixture"
            moved = self.root / "git-fixture-hidden"
            origin.rename(moved)
            try:
                warm, logs = self.render("-- warm template\n{{ fixture_macros.named(var('prefix') ~ 'warm') }}", [self.git_source], vars=variables)
                self.assertIn("Using cached dbt dependencies", logs)
                self.assertIn('"cold"', cold)
                self.assertIn('"warm"', warm)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                    _render("{{ fixture_macros.named() }}", [self.git_source], "bigquery", vars=variables, no_cache=True)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                    render_template("{{ fixture_macros.named() }}", [self.git_source], "bigquery", vars={"prefix": "changed"})
            finally:
                moved.rename(origin)

    def test_dependency_revision_vars_are_resolved_again_when_vars_change(self):
        entry = {**self.git_source, "revision": "{{ var('revision') }}"}
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(self.root / "revision-vars-cache")}):
            sql, _ = self.render("{{ fixture_macros.no_args() }}", [entry], vars={"revision": self.git_source["revision"]})
            self.assertEqual(sql.strip(), "SELECT 42 AS answer")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                render_template("{{ fixture_macros.no_args() }}", [entry], "bigquery", vars={"revision": "missing-revision"})

    def test_concurrent_cold_calls_share_only_dependencies(self):
        cache = self.root / "concurrent-cache"
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(cache)}), contextlib.redirect_stderr(io.StringIO()):
            with ThreadPoolExecutor(max_workers=3) as pool:
                outputs = list(pool.map(
                    lambda value: render_template("{{ fixture_macros.named(" + json.dumps(value) + ") }}", [self.git_source], "bigquery", vars={"shared": True}),
                    ["first", "second", "third"],
                ))
        for value, sql in zip(("first", "second", "third"), outputs):
            self.assertIn(json.dumps(value), sql)
        self.assertEqual(len(list((cache / "index").glob("*.json"))), 1)
