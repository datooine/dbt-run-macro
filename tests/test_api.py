import contextlib
import io
import json
import shutil
import subprocess
import unittest
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from unittest.mock import patch

import yaml
from support import LOCAL_SOURCE

import dbt_run_macro
from dbt_run_macro import render
from dbt_run_macro.adapters import runtime_versions
from dbt_run_macro.api import _render


class ApiTests(unittest.TestCase):
    def test_public_api_exports_render(self):
        self.assertIs(dbt_run_macro.render, render)
        self.assertFalse(hasattr(dbt_run_macro, "invoke"))

    def test_worker_logs_are_diagnostics_and_workspace_is_removed(self):
        workspaces = []

        def worker(command, **kwargs):
            workspace = kwargs["cwd"]
            workspaces.append(workspace)
            request = json.loads(Path(command[-2]).read_text())
            self.assertIsInstance(request["vars"], str)
            self.assertEqual(yaml.safe_load(request["vars"]), {"value": "example"})
            self.assertEqual(request["packages"], [LOCAL_SOURCE])
            self.assertEqual(request["template"], "{{ fixture_macros.named(var('value')) }}")
            self.assertEqual(kwargs["env"]["DBT_INTROSPECT"], "false")
            self.assertEqual(kwargs["env"]["DBT_DISABLE_VERSION_CHECK"], "true")
            Path(command[-1]).write_text(json.dumps({"sql": "SELECT 1\n"}))
            return subprocess.CompletedProcess(command, 0, "dbt diagnostics\n")

        diagnostics = io.StringIO()
        with patch("dbt_run_macro.api.subprocess.run", side_effect=worker), contextlib.redirect_stderr(diagnostics):
            sql = render("{{ fixture_macros.named(var('value')) }}", [LOCAL_SOURCE, LOCAL_SOURCE], "bigquery", vars={"value": "example"})
        self.assertEqual(sql, "SELECT 1\n")
        self.assertEqual(diagnostics.getvalue(), "dbt diagnostics\n")
        self.assertFalse(workspaces[0].exists())

    def test_failure_is_retained_only_when_requested(self):
        workspaces = []

        def worker(command, **kwargs):
            workspaces.append(kwargs["cwd"])
            Path(command[-1]).write_text(json.dumps({"error": "compile failed", "kind": "runtime"}))
            return subprocess.CompletedProcess(command, 1, "logs\n")

        with patch("dbt_run_macro.api.subprocess.run", side_effect=worker):
            for keep in (False, True):
                diagnostics = io.StringIO()
                with contextlib.redirect_stderr(diagnostics), self.assertRaisesRegex(RuntimeError, "compile failed"):
                    _render("{{ fixture_macros.named() }}", [LOCAL_SOURCE], "bigquery", keep_project=keep)
                self.assertEqual(workspaces[-1].exists(), keep)
                if keep:
                    self.addCleanup(shutil.rmtree, workspaces[-1])
                    self.assertIn(str(workspaces[-1]), diagnostics.getvalue())

    def test_no_partial_sql_when_worker_has_no_valid_result(self):
        with patch("dbt_run_macro.api.subprocess.run", return_value=subprocess.CompletedProcess([], 9, "SELECT partial\n")):
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as output:
                with self.assertRaisesRegex(RuntimeError, "without a valid result"):
                    render("{{ fixture_macros.named() }}", [LOCAL_SOURCE], "bigquery")
            self.assertEqual(output.getvalue(), "")

    def test_missing_dbt_has_actionable_error(self):
        with patch("dbt_run_macro.adapters.version", side_effect=PackageNotFoundError("dbt")):
            with self.assertRaisesRegex(ValueError, "dbt-run-macro"):
                runtime_versions("bigquery")

    def test_only_supported_v2_versions_are_accepted(self):
        with patch("dbt_run_macro.adapters.distribution", side_effect=PackageNotFoundError):
            for version in ("1.10.23", "2.0.19", "2.1.0", "3.0.0"):
                with self.subTest(version=version), patch("dbt_run_macro.adapters.version", return_value=version):
                    with self.assertRaisesRegex(ValueError, "2.0.20"):
                        runtime_versions("bigquery")
            for version in ("2.0.20", "2.0.21"):
                with self.subTest(version=version), patch("dbt_run_macro.adapters.version", return_value=version):
                    self.assertEqual(runtime_versions("bigquery"), {"dbt": version, "adapter": "bigquery"})

    def test_legacy_distributions_cannot_share_the_v2_namespace(self):
        for legacy in ("dbt-core", "dbt-oss"):
            def installed(name):
                if name == legacy:
                    return object()
                raise PackageNotFoundError(name)

            with self.subTest(distribution=legacy), patch("dbt_run_macro.adapters.version", return_value="2.0.20"):
                with patch("dbt_run_macro.adapters.distribution", side_effect=installed):
                    with self.assertRaisesRegex(ValueError, legacy):
                        runtime_versions("bigquery")
