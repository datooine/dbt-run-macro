"""Run the shipped examples against real, pinned Hub and Git packages.

This separate discovery directory requires network access only to warm the
dependency snapshot. Every example then runs with the offline test guard.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from support import offline_environment  # noqa: E402

SHELL = shutil.which("sh")
GIT_SOURCE = {
    "git": "https://github.com/dbt-labs/dbt-utils.git",
    "revision": "49b932cb1f6fd0f7dfbf9048512db6415f570b20",
}
HUB_PACKAGE = "dbt-labs/dbt_utils@1.4.1"
SESSIONIZE_PACKAGE = "git+https://github.com/datooine/dbt-event-patterns.git@0.1.0"
ADAPTERS = ("bigquery", "snowflake", "duckdb")


def normalized_sql(sql):
    return " ".join(sql.split())


class ExampleSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform == "linux" and SHELL is None:
            raise RuntimeError("The Linux smoke job requires POSIX sh to run the CLI examples")
        temporary = tempfile.TemporaryDirectory(prefix="dbt-real-package-examples-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name).resolve()
        cls.cwd = cls.root / "outside-checkout"
        cls.cwd.mkdir()
        if cls.cwd.is_relative_to(PROJECT_ROOT):
            raise RuntimeError("The smoke examples must execute from outside the checkout")
        cls.environment = {**os.environ, **offline_environment(cls.root)}
        cls.environment["PATH"] = os.pathsep.join(
            [str(Path(sys.executable).parent), os.environ.get("PATH", "")]
        )
        cls.results = {}

        # Fetch the real Hub and Git packages before installing the network guard.
        # A separate native cache keeps the blocked phase independent of dbt's
        # own download cache; only our package snapshot is carried forward.
        warm_environment = os.environ.copy()
        warm_environment.pop("DBT_RUN_MACRO_TEST_OFFLINE", None)
        warm_environment.pop("DBT_RUN_MACRO_TEST_ATTEMPTS", None)
        warm_environment.update(
            DBT_RUN_MACRO_CACHE_DIR=str(cls.root / "cache"),
            XDG_CACHE_HOME=str(cls.root / "warm-native-cache"),
        )
        cls.warm_environment = warm_environment
        warm_commands = []
        for adapter in ADAPTERS:
            for name, variables in (
                ("generate_surrogate_key", None), ("combined", {"minimum_quantity": 0}),
            ):
                command = [
                    sys.executable, "-m", "dbt_run_macro",
                    str(PROJECT_ROOT / "examples" / f"{name}.sql"),
                    "--adapter", adapter, "--packages", HUB_PACKAGE, "--dry-run",
                ]
                if variables is not None:
                    command.extend([
                        "--vars", json.dumps(variables, sort_keys=True, ensure_ascii=True),
                    ])
                warm_commands.append(command)
        warm_commands.append(
            [
                sys.executable, "-m", "dbt_run_macro",
                str(PROJECT_ROOT / "examples" / "sessionize_events.sql"),
                "--adapter", "bigquery", "--packages", SESSIONIZE_PACKAGE,
                "--vars", json.dumps({"inactivity_seconds": 300}, sort_keys=True, ensure_ascii=True),
                "--dry-run",
            ],
        )
        for command in warm_commands:
            warm = subprocess.run(
                command, cwd=cls.cwd, env=warm_environment, capture_output=True,
                encoding="utf-8", check=False, timeout=300,
            )
            if warm.returncode or warm.stdout or "dbt_project.yml" not in warm.stderr:
                raise RuntimeError(
                    f"Could not warm the real dependency cache with --dry-run\n"
                    f"exit status: {warm.returncode}\nstdout:\n{warm.stdout}\nstderr:\n{warm.stderr}"
                )
        if not list((cls.root / "cache" / "index").glob("*.json")):
            raise RuntimeError("The dry runs did not create reusable dependency snapshots")
        if (cls.root / "native-cache").exists():
            raise RuntimeError("The example renderings must start with a fresh native dbt cache")

    def tearDown(self):
        attempts = self.root / "offline-attempts.txt"
        self.assertFalse(attempts.exists(), attempts.read_text() if attempts.exists() else "")

    def render(self, name, suffix):
        key = (name, suffix)
        if key not in self.results:
            script = PROJECT_ROOT / "examples" / f"{name}.{suffix}"
            command = [sys.executable if suffix == "py" else SHELL, str(script)]
            self.results[key] = subprocess.run(
                command, cwd=self.cwd, env=self.environment, capture_output=True,
                encoding="utf-8", check=False, timeout=90,
            )
        result = self.results[key]
        return self.checked_sql(result)

    def checked_sql(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.endswith("\n"), repr(result.stdout))
        self.assertEqual(result.stdout, result.stdout.rstrip() + "\n")
        self.assertRegex(result.stdout, r"(?i)^\s*with\b")
        self.assertIn("Using cached dbt dependencies", result.stderr)
        self.assertNotIn("Using cached dbt dependencies", result.stdout)
        self.assertNotRegex(
            result.stdout,
            r"(?im)^\s*(?:dbt-run-macro:|Running with dbt|Encountered an error|\x1b)",
        )
        return result.stdout

    def render_template(self, name, adapter, interface, variables):
        template = PROJECT_ROOT / "examples" / f"{name}.sql"
        if interface == "sdk":
            command = [
                sys.executable, "-c",
                "import sys; from pathlib import Path; from dbt_run_macro import render; "
                f"sys.stdout.write(render(Path({str(template)!r}).read_text(encoding='utf-8'), "
                f"[{HUB_PACKAGE!r}], {adapter!r}, vars={variables!r}))",
            ]
        else:
            command = [
                "dbt-run-macro", str(template), "--adapter", adapter, "--packages", HUB_PACKAGE,
            ]
            if variables is not None:
                command.extend([
                    "--vars", json.dumps(variables, sort_keys=True, ensure_ascii=True),
                ])
        result = subprocess.run(
            command, cwd=self.cwd, env=self.environment, capture_output=True,
            encoding="utf-8", check=False, timeout=90,
        )
        return self.checked_sql(result)

    def assert_surrogate_key(self, sql, *, adapter="bigquery", nulls_as_empty=False):
        string_type = "string" if adapter == "bigquery" else "TEXT"
        if adapter == "bigquery":
            self.assertRegex(sql, r"(?i)to_hex\s*\(\s*md5\s*\(")
        else:
            self.assertRegex(sql, r"(?i)md5\s*\(\s*cast\s*\(")
            self.assertNotRegex(sql, r"(?i)to_hex\s*\(")
        for field in ("customer_id", "order_id"):
            self.assertRegex(sql, rf"(?i)cast\s*\(\s*{field}\s+as\s+{string_type}\s*\)")
        if nulls_as_empty:
            self.assertNotIn("_dbt_utils_surrogate_key_null_", sql)
            self.assertRegex(
                sql, rf"(?i)coalesce\s*\(\s*cast\s*\(customer_id as {string_type}\), ''\)",
            )
        else:
            self.assertIn("_dbt_utils_surrogate_key_null_", sql)
        self.assertIn("'-'", sql)
        compact = normalized_sql(sql)
        self.assertIn(
            "SELECT 1 AS customer_id, 101 AS order_id "
            "UNION ALL SELECT 1, 102 UNION ALL SELECT 2, 201",
            compact,
        )
        self.assertRegex(compact, r"(?i)as surrogate_key\s+from orders\s*$")
        self.assertNotIn("{{", sql)

    def assert_deduplicate(self, sql):
        compact = normalized_sql(sql)
        self.assertIn(
            "SELECT 1 AS customer_id, 10 AS updated_at "
            "UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30",
            compact,
        )
        self.assertRegex(sql, r"(?i)array_agg\s*\(")
        self.assertRegex(compact, r"(?i)order by updated_at DESC\s+limit 1")
        self.assertRegex(compact, r"(?i)\[\s*offset\s*\(\s*0\s*\)\s*\]")
        self.assertRegex(compact, r"(?i)group by customer_id\b")
        self.assertRegex(compact, r"(?i)^WITH updates AS\s*\(")
        self.assertRegex(compact, r"(?i)from updates\b")
        self.assertRegex(compact, r"(?i)\), result AS\s*\(")
        self.assertRegex(compact, r"(?i)SELECT \* FROM result\s*$")
        self.assertNotIn("{{", sql)

    def assert_combined(self, sql, *, adapter="bigquery"):
        compact = normalized_sql(sql)
        string_type = "string" if adapter == "bigquery" else "TEXT"
        self.assertEqual(len(re.findall(r"(?i)\bmd5\s*\(", sql)), 2)
        self.assertEqual(
            len(re.findall(rf"(?i)cast\s*\(\s*customer_id\s+as\s+{string_type}", sql)), 2,
        )
        self.assertEqual(
            len(re.findall(rf"(?i)cast\s*\(\s*order_id\s+as\s+{string_type}", sql)), 1,
        )
        self.assertRegex(compact, r"(?i)\( revenue \) / nullif\( \( quantity \), 0\)")
        self.assertRegex(compact, r"(?i)as unit_revenue FROM orders WHERE quantity >= 0\s*$")
        self.assertIn("UNION ALL SELECT 1, 102, 20, 0", compact)
        self.assertIn("UNION ALL SELECT 2, 201, 18, 2", compact)
        self.assertNotIn("{{", sql)
        self.assertNotIn("var(", sql)

    def assert_sessionize_events(self, sql):
        compact = normalized_sql(sql)
        self.assertRegex(compact, r"(?i)^WITH events AS\s*\(")
        for event, time in (
            ("a", "10:00"), ("b", "10:03"), ("c", "10:08"), ("d", "10:14"), ("e", "10:16"),
        ):
            self.assertIn(f"'{event}'", sql)
            self.assertIn(f"2026-01-01 {time}:00+00", sql)
        self.assertRegex(compact, r"(?i)\), sessionized AS\s*\(\s*WITH __dep_source AS")
        self.assertRegex(compact, r"(?i)FROM events AS src")
        self.assertRegex(compact, r"(?i)LAG\(__dep_event_ts\) OVER")
        self.assertRegex(compact, r"(?i)TIMESTAMP_ADD\(__dep_previous_event_ts, INTERVAL 300 SECOND\)")
        self.assertIn("TO_HEX(SHA256(TO_JSON_STRING(STRUCT(", sql)
        for column in (
            "session_id", "session_start_ts", "session_end_ts", "session_event_count",
            "session_event_seq_num_asc", "session_event_seq_num_desc",
        ):
            self.assertIn(f"`{column}`", sql)
        self.assertRegex(compact, r"(?i)FROM sessionized ORDER BY user_id, event_at, event_id\s*$")
        self.assertNotIn("{{", sql)
        self.assertNotIn("var(", sql)

    def test_python_surrogate_key(self):
        self.assert_surrogate_key(self.render("generate_surrogate_key", "py"))

    def test_python_deduplicate(self):
        self.assert_deduplicate(self.render("deduplicate", "py"))

    def test_python_combined(self):
        self.assert_combined(self.render("combined", "py"))

    def test_python_sessionize_events(self):
        self.assert_sessionize_events(self.render("sessionize_events", "py"))

    def assert_adapter_templates(self, adapter):
        for name, variables, assertion in (
            ("generate_surrogate_key", None, self.assert_surrogate_key),
            ("combined", {"minimum_quantity": 0}, self.assert_combined),
        ):
            with self.subTest(template=name, adapter=adapter):
                sdk_sql = self.render_template(name, adapter, "sdk", variables)
                cli_sql = self.render_template(name, adapter, "cli", variables)
                assertion(sdk_sql, adapter=adapter)
                assertion(cli_sql, adapter=adapter)
                self.assertEqual(normalized_sql(sdk_sql), normalized_sql(cli_sql))

    def test_snowflake_templates(self):
        self.assert_adapter_templates("snowflake")

    def test_duckdb_templates(self):
        self.assert_adapter_templates("duckdb")

    def test_commit_pinned_public_git_source_without_hub_download(self):
        command = [
            sys.executable, "-m", "dbt_run_macro",
            str(PROJECT_ROOT / "examples" / "generate_surrogate_key.sql"),
            "--adapter", "bigquery", "--packages", json.dumps(GIT_SOURCE),
            "--vars", '{"surrogate_key_treat_nulls_as_empty_strings": true}',
        ]
        warm = subprocess.run(
            [*command, "--dry-run"], cwd=self.cwd, env=self.warm_environment,
            capture_output=True, encoding="utf-8", check=False, timeout=300,
        )
        self.assertEqual(warm.returncode, 0, warm.stderr)
        self.assertEqual(warm.stdout, "")
        self.assertIn(GIT_SOURCE["revision"], warm.stderr)
        self.assertIn(GIT_SOURCE["git"], warm.stderr)
        environment = {**self.environment, "XDG_CACHE_HOME": str(self.root / "git-native-cache")}
        result = subprocess.run(
            command, cwd=self.cwd, env=environment, capture_output=True,
            encoding="utf-8", check=False, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Using cached dbt dependencies", result.stderr)
        self.assertNotIn("Using cached dbt dependencies", result.stdout)
        self.assertTrue(result.stdout.endswith("\n"))
        self.assert_surrogate_key(result.stdout, nulls_as_empty=True)

    @unittest.skipUnless(SHELL, "POSIX sh is unavailable")
    def test_shell_surrogate_key_matches_python(self):
        sql = self.render("generate_surrogate_key", "sh")
        self.assert_surrogate_key(sql)
        self.assertEqual(normalized_sql(sql), normalized_sql(self.render("generate_surrogate_key", "py")))

    @unittest.skipUnless(SHELL, "POSIX sh is unavailable")
    def test_shell_deduplicate_matches_python(self):
        sql = self.render("deduplicate", "sh")
        self.assert_deduplicate(sql)
        self.assertEqual(normalized_sql(sql), normalized_sql(self.render("deduplicate", "py")))

    @unittest.skipUnless(SHELL, "POSIX sh is unavailable")
    def test_shell_combined_matches_python(self):
        sql = self.render("combined", "sh")
        self.assert_combined(sql)
        self.assertEqual(normalized_sql(sql), normalized_sql(self.render("combined", "py")))

    @unittest.skipUnless(SHELL, "POSIX sh is unavailable")
    def test_shell_sessionize_events_matches_python(self):
        sql = self.render("sessionize_events", "sh")
        self.assert_sessionize_events(sql)
        self.assertEqual(normalized_sql(sql), normalized_sql(self.render("sessionize_events", "py")))
