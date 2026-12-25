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
from pathlib import Path
from unittest.mock import patch

import yaml
from support import LOCAL_SOURCE, git_package, offline_environment

from dbt_run_macro import render

ADAPTER_SQL = {
    "bigquery": {
        "quote": "`user_id`", "string": "string",
        "hash": "to_hex(md5(cast('customer' as string)))",
        "relation": "`analytics`.`raw`.`events`",
    },
    "snowflake": {
        "quote": '"user_id"', "string": "TEXT",
        "hash": "md5(cast('customer' as TEXT))",
        "relation": "analytics.raw.events",
    },
    "duckdb": {
        "quote": '"user_id"', "string": "TEXT",
        "hash": "md5(cast('customer' as TEXT))",
        "relation": '"analytics"."raw"."events"',
    },
}
PORTABLE_TEMPLATE = """SELECT {{ adapter.quote('user_id') }} AS quoted_user_id,
       {{ dbt.hash("'customer'") }} AS customer_hash,
       CAST('customer' AS {{ dbt.type_string() }}) AS customer_string,
       {{ var('amount') }} AS amount,
       {{ 'TRUE' if var('enabled') else 'FALSE' }} AS enabled,
       '{{ target.type }}' AS adapter_type,
       '{{ fixture_macros.adapter_probe(var('label')) }}' AS dispatched,
       '{{ var('missing', 'fallback') }}' AS default_value
FROM {{ api.Relation.create(database='analytics', schema='raw', identifier='events') }}
"""


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="dbt-adapter-tests-")
        cls.root = Path(cls.temporary.name).resolve()
        cls.git_source = git_package(cls.root)
        cls.environment = patch.dict(os.environ, {
            **offline_environment(cls.root),
            "SNOWFLAKE_ACCOUNT": "caller-account-unused",
            "SNOWFLAKE_USER": "caller-user-unused",
            "SNOWFLAKE_PASSWORD": "caller-password-unused",
        })
        cls.environment.start()

    @classmethod
    def tearDownClass(cls):
        cls.environment.stop()
        cls.temporary.cleanup()

    def tearDown(self):
        attempts = self.root / "offline-attempts.txt"
        self.assertFalse(attempts.exists(), attempts.read_text() if attempts.exists() else "")

    def sdk(self, template, adapter, packages=None, *, vars=None):
        diagnostics, output = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(diagnostics), contextlib.redirect_stdout(output):
            sql = render(template, [LOCAL_SOURCE] if packages is None else packages, adapter, vars=vars)
        self.assertEqual(output.getvalue(), "")
        return sql, diagnostics.getvalue()

    def cli(self, template, adapter, *, options=()):
        model = self.root / f"{self._testMethodName}-{adapter}.sql"
        model.write_text(template, encoding="utf-8")
        return subprocess.run([
            sys.executable, "-m", "dbt_run_macro", str(model), "--adapter", adapter,
            "--packages", json.dumps(LOCAL_SOURCE),
            "--vars", "{amount: 7, enabled: true, label: native}", *options,
        ], capture_output=True, encoding="utf-8", check=False)

    def assert_portable_sql(self, sql, adapter):
        expected = ADAPTER_SQL[adapter]
        self.assertIn(f"{expected['quote']} AS quoted_user_id", sql)
        self.assertIn(f"{expected['hash']} AS customer_hash", sql)
        self.assertIn(f"CAST('customer' AS {expected['string']}) AS customer_string", sql)
        self.assertIn("7 AS amount", sql)
        self.assertIn("TRUE AS enabled", sql)
        self.assertIn(f"'{adapter}' AS adapter_type", sql)
        self.assertIn(f"'{adapter}:native' AS dispatched", sql)
        self.assertIn("'fallback' AS default_value", sql)
        self.assertRegex(sql, re.escape(f"FROM {expected['relation']}") + r"\s*$")

    def test_sdk_uses_native_adapter_sql_vars_relations_and_package_dispatch(self):
        for adapter in ADAPTER_SQL:
            with self.subTest(adapter=adapter):
                sql, _ = self.sdk(PORTABLE_TEMPLATE, adapter, vars={"amount": 7, "enabled": True, "label": "native"})
                self.assert_portable_sql(sql, adapter)

    def test_cli_retains_explicit_offline_profiles_and_duckdb_database_barrier(self):
        for adapter in ADAPTER_SQL:
            with self.subTest(adapter=adapter):
                result = self.cli(PORTABLE_TEMPLATE, adapter, options=("--keep-project",))
                match = re.search(r"Kept dbt project: (.+)", result.stderr)
                self.assertIsNotNone(match, result.stderr)
                project = Path(match.group(1))
                self.addCleanup(shutil.rmtree, project)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_portable_sql(result.stdout, adapter)
                profiles = yaml.safe_load((project / "profiles.yml").read_text(encoding="utf-8"))
                profile = profiles["dbt_run_macro_generated"]["outputs"]["offline"]
                self.assertEqual(profile["type"], adapter)
                self.assertEqual(profile["threads"], 1)
                self.assertNotIn("caller-", json.dumps(profile))
                if adapter == "bigquery":
                    self.assertEqual(profile["method"], "oauth-secrets")
                    self.assertIn("placeholder", profile["token"])
                elif adapter == "snowflake":
                    self.assertEqual(profile["authenticator"], "snowflake")
                    self.assertIn("offline", profile["account"])
                    self.assertIn("offline", profile["user"])
                    self.assertIn("placeholder", profile["password"])
                else:
                    database = project / profile["path"]
                    self.assertEqual(database.parent, project / "profiles.yml")
                    self.assertTrue(database.parent.is_file())
                    self.assertFalse(database.parent.is_dir())
                    self.assertFalse(database.exists())
                    databases = [path for path in project.rglob("*") if path.is_file() and (
                        path.name == ":memory:" or path.suffix in (".db", ".duckdb", ".sqlite")
                    )]
                    self.assertEqual(databases, [])

    def assert_database_failure(self, detail, adapter):
        self.assertIn("unsupported", detail)
        if adapter == "duckdb" and any(text in detail.lower() for text in ("not a directory", "notdirectory")):
            self.assertIn("profiles.yml", detail)
            self.assertIn("dbt_run_macro_offline.duckdb", detail)

    def test_sdk_rejects_queries_and_catalog_access_for_new_adapters_without_stdout(self):
        templates = (
            "{{ fixture_macros.warehouse_query() }}",
            "{% set result = adapter.execute('SELECT 41+1 AS n', fetch=true) %} SELECT 99 AS should_not_render",
            "{{ fixture_macros.warehouse_catalog(api.Relation.create(database='analytics', schema='raw', identifier='events')) }}",
        )
        for adapter in ("snowflake", "duckdb"):
            for template in templates:
                with self.subTest(adapter=adapter, template=template):
                    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
                        with self.assertRaises(RuntimeError) as failure:
                            render(template, [LOCAL_SOURCE], adapter)
                    self.assertEqual(output.getvalue(), "")
                    self.assert_database_failure(str(failure.exception), adapter)

    def test_cli_rejects_queries_and_catalog_access_for_new_adapters_without_sql(self):
        templates = (
            "{{ fixture_macros.warehouse_query() }}",
            "{% set result = adapter.execute('SELECT 41+1 AS n', fetch=true) %} SELECT 99 AS should_not_render",
            "{{ fixture_macros.warehouse_catalog(api.Relation.create(database='analytics', schema='raw', identifier='events')) }}",
        )
        for adapter in ("snowflake", "duckdb"):
            for template in templates:
                with self.subTest(adapter=adapter, template=template):
                    result = self.cli(template, adapter)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assert_database_failure(result.stderr, adapter)

    def test_same_git_dependency_has_separate_reusable_cache_entries_per_adapter(self):
        cache = self.root / "adapter-cache"
        template = "SELECT '{{ fixture_macros.adapter_probe('cached') }}' AS dispatched"
        with patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(cache)}):
            for count, adapter in enumerate(ADAPTER_SQL, start=1):
                with self.subTest(adapter=adapter, cold=True):
                    sql, logs = self.sdk(template, adapter, [self.git_source])
                    self.assertEqual(sql.strip(), f"SELECT '{adapter}:cached' AS dispatched")
                    self.assertNotIn("Using cached dbt dependencies", logs)
                    self.assertEqual(len(list((cache / "index").glob("*.json"))), count)
                    self.assertEqual(len(list((cache / "entries").iterdir())), count)
            origin = self.root / "git-fixture"
            hidden = self.root / "git-fixture-hidden"
            origin.rename(hidden)
            try:
                for adapter in ADAPTER_SQL:
                    with self.subTest(adapter=adapter, cold=False):
                        sql, logs = self.sdk(template, adapter, [self.git_source])
                        self.assertEqual(sql.strip(), f"SELECT '{adapter}:cached' AS dispatched")
                        self.assertIn("Using cached dbt dependencies", logs)
            finally:
                hidden.rename(origin)
