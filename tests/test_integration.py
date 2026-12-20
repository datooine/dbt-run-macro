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

from support import SECOND_SOURCE, binding, git_package, offline_environment

from dbt_run_macro import render as render_template
from dbt_run_macro.api import _render


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="dbt-run-macro-tests-")
        cls.root = Path(cls.temporary.name).resolve()
        cls.git_source = git_package(cls.root)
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

    def render(self, template, macros=(), *, context=None, **controls):
        diagnostics = io.StringIO()
        output = io.StringIO()
        renderer = _render if controls else render_template
        with contextlib.redirect_stderr(diagnostics), contextlib.redirect_stdout(output):
            sql = renderer(template, list(macros), "bigquery", context=context, **controls)
        self.assertEqual(output.getvalue(), "")
        return sql, diagnostics.getvalue()

    def cli(self, template="{{ no_args() }}", macros=None, *, context=None, options=(), filename=None):
        number = getattr(self, "cli_number", 0) + 1
        self.cli_number = number
        stem = f"{self._testMethodName}-{number}"
        model = self.root / (filename or f"{stem}.sql")
        declarations = self.root / f"{stem}-macros.json"
        model.write_text(template, encoding="utf-8")
        declarations.write_text(json.dumps([binding("no_args")] if macros is None else macros), encoding="utf-8")
        command = [
            sys.executable, "-m", "dbt_run_macro", str(model),
            "--adapter", "bigquery", "--macros", str(declarations),
        ]
        if context is not None:
            data = self.root / f"{stem}-context.json"
            data.write_text(json.dumps(context), encoding="utf-8")
            command.extend(["--context", str(data)])
        return subprocess.run(
            [*command, *options], capture_output=True, encoding="utf-8", check=False,
        )

    def test_full_sql_without_macro_bindings(self):
        sql, _ = self.render("SELECT {{ data.value }} AS n", context={"value": 7})
        self.assertEqual(sql.strip(), "SELECT 7 AS n")

    def test_native_relation_and_namespace_from_metadata(self):
        sql, _ = self.render("{{ physical_relation(data.relation) }}", [binding("physical_relation")], context={
            "relation": {"$relation": "`my-project.raw.events`"},
        })
        self.assertEqual(sql.strip(), "SELECT COUNT(*) AS n FROM `my-project`.`raw`.`events`")

    def test_multiple_ctes_are_explicit_and_never_automatically_wrap_sql(self):
        sql, _ = self.render(
            "WITH {{ input_ctes() }} {{ compare(data.left, data.right) }}",
            [binding("compare")], context={
                "left": {"$cte": "SELECT 1 AS x"}, "right": {"$cte": "SELECT 2 AS x"},
            },
        )
        self.assertRegex(sql, r"WITH __dbt_run_macro_[a-f0-9]+_input_0 AS")
        self.assertIn("_input_1 AS", sql)
        self.assertIn("SELECT 1 AS x", sql)
        self.assertIn("SELECT 2 AS x", sql)
        self.assertIn("UNION ALL", sql)
        self.assertNotIn("_result", sql)
        self.assertRegex(sql, r"FROM __dbt_run_macro_[a-f0-9]+_input_1\s*$")

    def test_expression_and_column_templates_preserve_scope(self):
        sql, _ = self.render(
            "{% set table = 'raw.orders' %}SELECT {{ ratio(data.a, data.b) | trim }} AS ratio FROM {{ table }}",
            [binding("safe_ratio", alias="ratio")], context={"a": "revenue", "b": "cost"},
        )
        self.assertEqual(sql.strip(), "SELECT SAFE_DIVIDE(revenue, cost) AS ratio FROM raw.orders")
        sql, _ = self.render(
            "{% for n in [1, 2] %}SELECT {{ columns(data.names) }} FROM table_{{ n }};{% endfor %}",
            [binding("columns")], context={"names": ["id", "name"]},
        )
        self.assertEqual(sql.strip(), "SELECT id, name FROM table_1;SELECT id, name FROM table_2;")

    def test_query_and_expression_macros_share_one_prepared_cte(self):
        sql, _ = self.render(
            "WITH {{ input_ctes() }}, first AS ({{ count_events(data.events) }}), "
            "second AS ({{ count_events(data.events) }}) "
            "SELECT {{ ratio('first.n', 'second.n') }} AS ratio FROM first CROSS JOIN second",
            [binding("count_events"), binding("safe_ratio", alias="ratio")],
            context={"events": {"$cte": "SELECT 1 AS event_id"}},
        )
        names = re.findall(r"__dbt_run_macro_[a-f0-9]+_input_0", sql)
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 1)
        self.assertEqual(sql.count("SELECT 1 AS event_id"), 1)
        self.assertNotIn("_input_1", sql)
        self.assertIn("SAFE_DIVIDE(first.n, second.n)", sql)

    def test_repeated_alias_calls_have_distinct_arguments_and_defaults(self):
        sql, _ = self.render(
            "{{ first() | trim }} UNION ALL {{ second('custom', false) | trim }} "
            "UNION ALL {{ first(data.last, enabled=true) | trim }}",
            [binding("named", alias="first"), binding("named", alias="second")], context={"last": "third"},
        )
        self.assertIn('"default" AS value, TRUE AS enabled', sql)
        self.assertIn('"custom" AS value, FALSE AS enabled', sql)
        self.assertIn('"third" AS value, TRUE AS enabled', sql)

    def test_native_list_and_dict_returns_support_nesting_and_loops(self):
        sql, _ = self.render(
            "{% set record = payload('native') %}"
            "{% for n in numbers(2, 5) %}"
            "SELECT {{ ratio(n, 2) }} AS ratio, '{{ record.value }}' AS label"
            "{% if not loop.last %} UNION ALL {% endif %}{% endfor %}",
            [binding("native_values", alias="numbers"), binding("native_record", alias="payload"),
             binding("safe_ratio", alias="ratio")],
        )
        for number in (2, 3, 4):
            self.assertIn(f"SAFE_DIVIDE({number}, 2)", sql)
        self.assertEqual(sql.count("'native' AS label"), 3)
        sql, _ = self.render("{{ json_values(native_record(data.value)) }}", [
            binding("json_values"), binding("native_record"),
        ], context={"value": "nested"})
        self.assertEqual(json.loads(sql), {"value": "nested", "enabled": True})

    def test_call_blocks_forward_the_caller_to_the_bound_macro(self):
        sql, _ = self.render(
            "{% call labeled('outer') %}{{ data.value }}{% endcall %}",
            [binding("caller_select", alias="labeled")], context={"value": 7},
        )
        self.assertEqual(sql.strip(), "SELECT 'outer' AS label, 7 AS value")

    def test_template_ctes_and_empty_ctes(self):
        sql, _ = self.render(
            "WITH {{ input_ctes() }}, result AS ({{ count_events(data.relation) }}) SELECT * FROM result",
            [binding("count_events")], context={"relation": {"$cte": "SELECT 1 AS n"}},
        )
        self.assertIn("SELECT 1 AS n", sql)
        self.assertIn("result AS (", sql)
        sql, _ = self.render("{{ input_ctes() }}{{ no_args() }}", [binding("no_args")])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer")

    def test_nested_descriptors_and_native_json_types(self):
        sql, _ = self.render(
            "-- {{ input_ctes() | replace('\\n', ' ') }}\n{{ nested(data['values']) }}", [binding("nested")],
            context={"values": [
                {"relation": {"$relation": "p.raw.events"}},
                {"relation": {"$cte": "SELECT 1"}}, [None, True, False, 3, 2.5, {"ordinary": "yes"}],
            ]},
        )
        payload = json.loads(sql[sql.index('{'):])
        self.assertEqual((payload["database"], payload["schema"], payload["identifier"]), ("p", "raw", "events"))
        self.assertRegex(payload["cte"], r"__dbt_run_macro_[a-f0-9]+_input_0")
        self.assertEqual(payload["values"], [None, True, False, 3, 2.5, {"ordinary": "yes"}])

    def test_strings_are_data_and_not_jinja_code(self):
        values = {"text": "'\"\\\n{{ exceptions.raise_compiler_error('injected') }}", "unicode": "España 😀", "bool": True}
        sql, _ = self.render("{{ json_values(data) }}", [binding("json_values")], context=values)
        self.assertEqual(json.loads(sql), values)

    def test_integer_boundaries_round_trip_without_float_conversion(self):
        values = {
            "minimum": -(2**63), "signed_maximum": 2**63 - 1,
            "unsigned_minimum": 2**63, "maximum": 2**64 - 1, "booleans": [True, False],
        }
        sql, _ = self.render("{{ json_values(data) }}", [binding("json_values")], context=values)
        payload = json.loads(sql)
        self.assertEqual(payload, values)
        for name in ("minimum", "signed_maximum", "unsigned_minimum", "maximum"):
            self.assertIs(type(payload[name]), int)
        self.assertIs(payload["booleans"][0], True)
        self.assertIs(payload["booleans"][1], False)

    def test_cli_integer_overflow_is_a_validation_error_without_sql(self):
        result = self.cli("{{ json_values(data) }}", [binding("json_values")], context={"value": 2**64})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("context.value", result.stderr)

    def test_no_arguments_defaults_and_dispatch(self):
        sql, _ = self.render("{{ no_args() }}", [binding("no_args")])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer")
        sql, _ = self.render("{{ named() }}", [binding("named")])
        self.assertIn('"default" AS value, TRUE AS enabled', sql)
        sql, _ = self.render("{{ dispatched(data.relation) }}", [binding("dispatched")], context={
            "relation": {"$relation": "p.s.t"},
        })
        self.assertIn("'bigquery' AS flavor FROM `p`.`s`.`t`", sql)

    def test_generic_test_macro_renders_sql_from_a_native_relation(self):
        sql, _ = self.render("{{ supplied(data.model) }}", [binding("test_supplied", alias="supplied")], context={
            "model": {"$relation": "p.s.t"},
        })
        self.assertEqual(sql.strip(), "SELECT 1 FROM `p`.`s`.`t`")

    def test_pure_package_macro_can_share_a_catalog_method_name(self):
        sql, _ = self.render("{{ get_relation() }}", [binding("get_relation")])
        self.assertEqual(sql.strip(), "SELECT 42 AS supplied_relation")
        sql, _ = self.render("{{ no_args() }};\n{{ fixture_macros.get_relation() }}", [binding("no_args")])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer;\nSELECT 42 AS supplied_relation")

    def test_multiple_packages_can_bind_identical_macro_names_under_distinct_aliases(self):
        sql, _ = self.render("{{ first() | trim }} UNION ALL {{ second() | trim }}", [
            binding("no_args", alias="first"), binding("no_args", alias="second", package=SECOND_SOURCE),
        ])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer UNION ALL SELECT 7 AS other_answer")

    def test_git_subdirectory_uses_installed_namespace_instead_of_directory_name(self):
        sql, _ = self.render("{{ answer() }}", [binding("no_args", alias="answer", package=self.git_subdirectory)])
        self.assertEqual(sql.strip(), "SELECT 42 AS answer")

    def test_aliases_cannot_shadow_installed_package_namespaces(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "namespace"):
            render_template("{{ fixture_macros() }}", [binding("no_args", alias="fixture_macros")], "bigquery")

    def test_comments_raw_blocks_and_quoted_alias_names_are_not_calls(self):
        template = (
            "{# {{ missing() }} #}{% raw %}-- {{ missing() }}\n{% endraw %}"
            "{{ no_args() }}\n-- {{ 'missing()' }}"
        )
        sql, _ = self.render(template, [binding("no_args"), binding("missing_macro", alias="missing")])
        self.assertEqual(sql.strip(), "-- {{ missing() }}\nSELECT 42 AS answer\n-- missing()")

    def test_cli_output_and_error_contract(self):
        success = self.cli("{{ noisy() }}", [binding("noisy")])
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertEqual(success.stdout.strip(), "SELECT 1 AS n")
        self.assertTrue(success.stdout.endswith("\n"))
        self.assertIn("fixture log", success.stderr)
        self.assertIn("fixture print", success.stderr)
        failed = self.cli("{{ missing_macro() }}", [binding("missing_macro")])
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertEqual(failed.stdout, "")
        for macros, context in (({}, None), ([{}], None), ([], [])):
            failed = self.cli("SELECT 1", macros, context=context)
            self.assertEqual(failed.returncode, 2, failed.stderr)
            self.assertEqual(failed.stdout, "")

    def test_cli_malformed_json_and_missing_files_are_validation_errors(self):
        malformed = self.root / "malformed.json"
        malformed.write_text("{", encoding="utf-8")
        for options in (
            ("--macros", str(malformed)), ("--context", str(malformed)),
            ("--macros", str(self.root / "missing.json")),
            ("--context", str(self.root / "missing.json")),
        ):
            with self.subTest(options=options):
                failed = self.cli(options=options)
                self.assertEqual(failed.returncode, 2, failed.stderr)
                self.assertEqual(failed.stdout, "")

    def test_cli_explicit_null_context_is_a_validation_error(self):
        context = self.root / "null-context.json"
        context.write_text("null", encoding="utf-8")
        result = self.cli(options=("--context", str(context)))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("object", result.stderr)

    def test_cli_invalid_package_sources_and_conflicting_revisions_emit_no_sql(self):
        original = json.loads(self.git_source)
        cases = (
            ([binding("no_args", package={"git": original["git"]})], "revision"),
            ([binding("no_args", alias="first", package=original),
              binding("named", alias="second", package={**original, "revision": "different-revision"})], "conflicting"),
        )
        for macros, diagnostic in cases:
            with self.subTest(macros=macros):
                result = self.cli("SELECT 1", macros)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(diagnostic, result.stderr.lower())

    def test_cli_template_file_and_dry_run(self):
        result = self.cli(
            "SELECT {{ ratio(data.a, data.b) }} AS ratio", [binding("safe_ratio", alias="ratio")],
            context={"a": "a", "b": "b"}, filename="model-without-extension",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SELECT SAFE_DIVIDE(a, b) AS ratio")
        result = self.cli("{{ missing_macro() }}", [binding("missing_macro")], options=("--dry-run", "--keep-project"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("models/__render.sql", result.stderr)
        path = Path(re.search(r"Kept dbt project: (.+)", result.stderr).group(1))
        self.addCleanup(shutil.rmtree, path)
        self.assertTrue((path / "models" / "__render.sql").is_file())
        self.assertFalse((path / "target" / "manifest.json").exists())

    def test_warehouse_macros_fail_without_network_or_credentials(self):
        for macro, arguments in (("warehouse_query", ""), ("warehouse_catalog", "data.relation")):
            with self.subTest(macro=macro), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "unsupported"):
                    render_template("{{ " + macro + "(" + arguments + ") }}", [binding(macro)], "bigquery", context={
                        "relation": {"$relation": "p.s.t"},
                    })

    def test_catalog_access_through_helpers_dispatch_and_aliases_fails(self):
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
                        render_template("{{ selected(data.relation) }}", [binding(macro, alias="selected")], "bigquery", context={
                            "relation": {"$relation": "p.s.t"},
                        })
                self.assertEqual(output.getvalue(), "")

    def test_catalog_access_in_the_template_fails(self):
        template = (
            "{% set relation = api.Relation.create(database='p', schema='s', identifier='t') %}"
            "{% set ignored = adapter.get_columns_in_relation(relation) %}{{ no_args() }}"
        )
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, r"model\..*__render uses adapter.get_columns_in_relation"):
                render_template(template, [binding("no_args")], "bigquery")
        self.assertEqual(output.getvalue(), "")

    def test_cli_catalog_failure_does_not_emit_compiled_sql(self):
        result = self.cli("{{ catalog(data.relation) }}", [binding("warehouse_catalog", alias="catalog")], context={
            "relation": {"$relation": "p.s.t"},
        })
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("catalog introspection are unsupported", result.stderr)
        self.assertIn("warehouse_catalog", result.stderr)

    def test_catalog_names_in_data_comments_and_raw_blocks_remain_data(self):
        values = {"get_relation": "adapter.get_columns_in_relation", "jinja": "{{ adapter.get_relation() }}"}
        sql, _ = self.render("{{ json_values(data) }}", [binding("json_values")], context=values)
        self.assertEqual(json.loads(sql), values)
        template = (
            "{# {{ adapter.get_relation() }} #}"
            "{% raw %}-- {{ adapter.get_columns_in_relation(relation) }}\n{% endraw %}"
            "{% set supplied = {'get_relation': 'supplied value'} %}"
            "{{ no_args() }}\n-- {{ supplied.get_relation }}"
        )
        sql, _ = self.render(template, [binding("no_args")])
        self.assertIn("SELECT 42 AS answer", sql)
        self.assertIn("-- {{ adapter.get_columns_in_relation(relation) }}", sql)
        self.assertIn("-- supplied value", sql)

    def test_cache_reuse_is_independent_of_context_aliases_and_template(self):
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(self.root / "reuse-cache")}):
            cold, logs = self.render("{{ named(data.value) }}", [binding("named", package=self.git_source)], context={"value": "cold"})
            self.assertNotIn("Using cached dbt dependencies", logs)
            origin = self.root / "git-fixture"
            moved = self.root / "git-fixture-hidden"
            origin.rename(moved)
            try:
                macros = [binding("named", alias="renamed", package=self.git_source)]
                warm, logs = self.render("-- warm template\n{{ renamed(data.value) }}", macros, context={"value": "warm"})
                self.assertIn("Using cached dbt dependencies", logs)
                self.assertIn('"cold"', cold)
                self.assertIn('"warm"', warm)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
                    _render("{{ renamed() }}", macros, "bigquery", no_cache=True)
            finally:
                moved.rename(origin)

    def test_concurrent_cold_calls_share_only_dependencies(self):
        cache = self.root / "concurrent-cache"
        macros = [binding("named", package=self.git_source)]
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(cache)}), contextlib.redirect_stderr(io.StringIO()):
            with ThreadPoolExecutor(max_workers=3) as pool:
                outputs = list(pool.map(
                    lambda value: render_template("{{ named(data.value) }}", macros, "bigquery", context={"value": value}),
                    ["first", "second", "third"],
                ))
        for value, sql in zip(("first", "second", "third"), outputs):
            self.assertIn(json.dumps(value), sql)
        self.assertEqual(len(list((cache / "index").glob("*.json"))), 1)
