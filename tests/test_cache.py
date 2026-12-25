import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from dbt_run_macro.dependencies import parse_package, resolve


class CacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dbt-run-macro-cache-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        environment = patch.dict(os.environ, {"DBT_RUN_MACRO_CACHE_DIR": str(self.cache)})
        environment.start()
        self.addCleanup(environment.stop)
        self.entry = {"git": "https://example.test/repository.git", "revision": "fixed-sha"}
        self.other = {"package": "owner/another_package", "version": "1.0.0"}
        self.versions = {"dbt": "2.0.20", "adapter": "bigquery"}
        self.counter = 0

    def project(self):
        self.counter += 1
        project = self.root / f"project-{self.counter}"
        project.mkdir()
        return project

    def local(self, name="local-source"):
        source = self.root / name
        source.mkdir()
        (source / "dbt_project.yml").write_text(f"name: {name.replace('-', '_')}\n")
        return {"local": str(source)}

    def install(self, project, entries=None, names=None, transitive=None):
        entries = [self.entry] if entries is None else entries
        names = ["actual_namespace", "second_namespace"][:len(entries)] if names is None else names

        def deps(command):
            self.assertEqual(command, "deps")
            installed = {*names, *(item["name"] for item in transitive or [])}
            for name in installed:
                package = project / "dbt_packages" / name
                package.mkdir(parents=True)
                (package / "dbt_project.yml").write_text(f"name: {name}\nversion: 1.0.0\n")
                (package / "macro.sql").write_text("SELECT 1")
            (project / "package-lock.yml").write_text(yaml.safe_dump({
                "packages": [
                    *({**entry, "name": name} for entry, name in zip(entries, names)),
                    *(transitive or []),
                ],
            }))
        return Mock(side_effect=deps)

    def test_reuse_and_versions_are_part_of_cache_identity(self):
        first = self.project()
        installer = self.install(first)
        self.assertEqual(
            resolve(first, [self.entry], self.versions, installer, False), ["actual_namespace"],
        )
        installer.assert_called_once()
        second = self.project()
        installer = Mock(side_effect=AssertionError("A cache hit must not run dbt deps"))
        resolve(second, [self.entry], self.versions, installer, False)
        self.assertEqual(
            (second / "dbt_packages" / "actual_namespace" / "macro.sql").read_text(), "SELECT 1",
        )
        self.assertFalse((second / "dbt_packages").is_symlink())
        for versions in (
            {**self.versions, "dbt": "2.0.21"}, {**self.versions, "adapter": "another-adapter"},
        ):
            project = self.project()
            installer = self.install(project)
            resolve(project, [self.entry], versions, installer, False)
            installer.assert_called_once()

    def test_complete_source_set_is_cached_once_and_installed_lock_order_is_stable(self):
        entries = [self.entry, self.other]
        first = self.project()
        installer = self.install(first, entries)
        self.assertEqual(
            resolve(first, entries, self.versions, installer, False),
            ["actual_namespace", "second_namespace"],
        )
        installer.assert_called_once_with("deps")
        second = self.project()
        installer = Mock(side_effect=AssertionError("The complete set must be reused"))
        self.assertEqual(
            resolve(second, list(reversed(entries)), self.versions, installer, False),
            ["actual_namespace", "second_namespace"],
        )
        self.assertEqual(len(list((self.cache / "index").glob("*.json"))), 1)
        self.assertTrue((second / "dbt_packages" / "second_namespace" / "macro.sql").is_file())
        (second / "dbt_packages" / "second_namespace" / "macro.sql").write_text("CHANGED")
        third = self.project()
        resolve(third, entries, self.versions, installer, False)
        self.assertEqual(
            (third / "dbt_packages" / "second_namespace" / "macro.sql").read_text(), "SELECT 1",
        )

    def test_adding_a_source_creates_a_new_complete_snapshot(self):
        first = self.project()
        resolve(first, [self.entry], self.versions, self.install(first), False)
        second = self.project()
        entries = [self.entry, self.other]
        installer = self.install(second, entries)
        resolve(second, entries, self.versions, installer, False)
        installer.assert_called_once_with("deps")
        self.assertEqual(len(list((self.cache / "index").glob("*.json"))), 2)

    def test_repeated_declarations_do_not_duplicate_installed_packages(self):
        project = self.project()
        installer = self.install(project, [self.entry, self.other])
        self.assertEqual(
            resolve(project, [self.entry, self.other, self.entry.copy()], self.versions, installer, False),
            ["actual_namespace", "second_namespace"],
        )
        installer.assert_called_once_with("deps")

    def test_empty_dependencies_need_no_lock_installer_or_cache(self):
        project = self.project()
        installer = Mock(side_effect=AssertionError("No dependencies need no deps command"))
        self.assertEqual(resolve(project, [], self.versions, installer, False), [])
        installer.assert_not_called()
        self.assertFalse((project / "package-lock.yml").exists())
        self.assertFalse(self.cache.exists())

    def test_conflicting_declarations_fail_before_installation(self):
        for entries in (
            [self.entry, {**self.entry, "revision": "different-sha"}],
            [self.other, {**self.other, "version": "2.0.0"}],
        ):
            with self.subTest(entries=entries):
                project = self.project()
                installer = Mock()
                with self.assertRaisesRegex(ValueError, "Conflicting declarations"):
                    resolve(project, entries, self.versions, installer, False)
                installer.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_distinct_sources_cannot_claim_the_same_namespace(self):
        project = self.project()
        entries = [self.entry, self.other]
        installer = self.install(project, entries, ["same_namespace", "same_namespace"])
        with self.assertRaisesRegex(RuntimeError, "same dbt namespace"):
            resolve(project, entries, self.versions, installer, False)
        installer.assert_called_once_with("deps")
        self.assertEqual(list((self.cache / "index").iterdir()), [])
        self.assertEqual(list((self.cache / "entries").iterdir()), [])

    def test_git_subdirectories_are_distinct_sources(self):
        project = self.project()
        entries = [{**self.entry, "subdirectory": path} for path in ("first", "second")]
        installer = self.install(project, entries)
        self.assertEqual(
            resolve(project, entries, self.versions, installer, False),
            ["actual_namespace", "second_namespace"],
        )
        installer.assert_called_once_with("deps")

    def test_v2_relative_local_lock_paths_need_no_custom_source_matching(self):
        project = self.project()
        entry = self.local()
        installer = self.install(project, [{"local": "../local-source"}])
        self.assertEqual(
            resolve(project, [entry], self.versions, installer, False), ["actual_namespace"],
        )
        installer.assert_called_once()

    def test_templated_sources_are_resolved_by_dbt_and_validated_from_installed_metadata(self):
        for entry, installed in (
            ({"local": "{{ var('directory') }}"}, {"local": "../local-source"}),
            ({"package": "{{ var('package') }}", "version": "1.0.0"},
             {"package": "owner/resolved_package", "version": "1.0.0"}),
        ):
            with self.subTest(entry=entry):
                project = self.project()
                installer = self.install(project, [installed])
                self.assertEqual(
                    resolve(project, [entry], self.versions, installer, False,
                            vars='{"directory":"../local-source","package":"owner/resolved_package"}'),
                    ["actual_namespace"],
                )
                installer.assert_called_once_with("deps")

    def test_all_transitive_package_metadata_is_validated(self):
        project = self.project()
        installer = self.install(project, transitive=[{
            "git": "https://example.test/transitive.git", "revision": "fixed", "name": "transitive",
        }])

        def corrupt_transitive(command):
            installer(command)
            (project / "dbt_packages" / "transitive" / "dbt_project.yml").write_text("name: wrong\n")

        with self.assertRaisesRegex(RuntimeError, "metadata does not match"):
            resolve(project, [self.entry], self.versions, corrupt_transitive, False)
        self.assertEqual(list((self.cache / "index").iterdir()), [])

    def test_mixed_local_and_remote_sources_bypass_the_whole_cache(self):
        entries = [self.entry, self.local()]
        for _ in range(2):
            project = self.project()
            installer = self.install(project, entries)
            self.assertEqual(
                resolve(project, entries, self.versions, installer, False),
                ["actual_namespace", "second_namespace"],
            )
            installer.assert_called_once_with("deps")
        self.assertFalse(self.cache.exists())

    def test_corrupt_lock_snapshot_is_rebuilt(self):
        first = self.project()
        resolve(first, [self.entry], self.versions, self.install(first), False)
        index = next((self.cache / "index").glob("*.json"))
        snapshot = self.cache / "entries" / json.loads(index.read_text())["snapshot"]
        (snapshot / "package-lock.yml").write_text("corrupted")
        second = self.project()
        installer = self.install(second)
        self.assertEqual(
            resolve(second, [self.entry], self.versions, installer, False), ["actual_namespace"],
        )
        installer.assert_called_once()

    def test_old_single_dependency_cache_format_is_not_reused(self):
        # Neither previous format includes native vars in its dependency identity.
        (self.cache / "index").mkdir(parents=True)
        for old in (
            {"format": 1, "package": self.entry, "versions": self.versions},
            {"format": 2, "packages": [self.entry], "versions": self.versions},
        ):
            old_key = hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
            (self.cache / "index" / f"{old_key}.json").write_text('{"snapshot":"old-format"}')
        project = self.project()
        installer = self.install(project)
        resolve(project, [self.entry], self.versions, installer, False)
        installer.assert_called_once()
        self.assertEqual(len(list((self.cache / "index").glob("*.json"))), 3)

    def test_native_vars_change_the_cache_identity_without_storing_their_values(self):
        first = self.project()
        variables = '{"revision":"first","token":"sensitive-test-value"}'
        resolve(first, [self.entry], self.versions, self.install(first), False, vars=variables)
        second = self.project()
        cached = Mock(side_effect=AssertionError("Identical native vars should reuse dependencies"))
        resolve(second, [self.entry], self.versions, cached, False, vars=variables)
        cached.assert_not_called()
        third = self.project()
        installer = self.install(third)
        resolve(third, [self.entry], self.versions, installer, False, vars='{"revision":"second"}')
        installer.assert_called_once_with("deps")
        records = list((self.cache / "index").glob("*.json"))
        self.assertEqual(len(records), 2)
        self.assertTrue(all("sensitive-test-value" not in path.read_text() for path in records))

    def test_failed_resolution_publishes_no_cache_record(self):
        first = self.project()
        with self.assertRaisesRegex(RuntimeError, "dependency failed"):
            resolve(
                first, [self.entry], self.versions,
                Mock(side_effect=RuntimeError("dependency failed")), False,
            )
        self.assertEqual(list((self.cache / "index").iterdir()), [])
        self.assertEqual(list((self.cache / "entries").iterdir()), [])
        second = self.project()
        self.assertEqual(
            resolve(second, [self.entry], self.versions, self.install(second), False),
            ["actual_namespace"],
        )

    def test_corrupt_package_metadata_is_rebuilt(self):
        first = self.project()
        resolve(first, [self.entry], self.versions, self.install(first), False)
        index = next((self.cache / "index").glob("*.json"))
        snapshot = self.cache / "entries" / json.loads(index.read_text())["snapshot"]
        (snapshot / "dbt_packages" / "actual_namespace" / "dbt_project.yml").write_text("null")
        second = self.project()
        installer = self.install(second)
        self.assertEqual(
            resolve(second, [self.entry], self.versions, installer, False), ["actual_namespace"],
        )
        installer.assert_called_once()

    def test_no_cache_and_transitive_local_dependencies_bypass_persistent_state(self):
        for no_cache, transitive in (
            (True, None), (False, [{"local": "/local/transitive", "name": "transitive"}]),
        ):
            project = self.project()
            installer = self.install(project, transitive=transitive)
            resolve(project, [self.entry], self.versions, installer, no_cache)
            installer.assert_called_once()
        self.assertEqual(list((self.cache / "index").iterdir()), [])
        self.assertEqual(list((self.cache / "entries").iterdir()), [])

    def test_cache_write_failure_keeps_successful_multi_source_resolution(self):
        project = self.project()
        entries = [self.entry, self.other]
        installer = self.install(project, entries)
        with patch("dbt_run_macro.dependencies._copy_packages", side_effect=OSError("cache is full")):
            self.assertEqual(
                resolve(project, entries, self.versions, installer, False),
                ["actual_namespace", "second_namespace"],
            )
        installer.assert_called_once()
        self.assertEqual(list((self.cache / "index").iterdir()), [])
        self.assertEqual(list((self.cache / "entries").iterdir()), [])


class PackageDeclarationTests(unittest.TestCase):
    def test_explicit_git_shorthand_preserves_native_urls_and_revisions(self):
        references = (
            ("https://github.com/owner/project.git", "v1.2.3"),
            ("ssh://git@github.com/owner/project.git", "release/v1.2.3"),
            ("file:///absolute/repository", "1a2b3c4d5e6f7890123456789012345678901234ab"),
            ("file:///absolute/repository", "fixture-tag"),
            ("https://github.com/owner/project.git", "123abcd"),
        )
        for repository, revision in references:
            with self.subTest(repository=repository, revision=revision):
                self.assertEqual(parse_package(f"git+{repository}@{revision}"), {
                    "git": repository, "revision": revision,
                })

    def test_git_shorthand_requires_an_explicit_supported_url_and_revision(self):
        for reference in (
            "git+https://github.com/owner/project.git",
            "git+https://github.com/owner/project.git@",
            "git+https://user@github.com/owner/project.git",
            "git+ssh://git@github.com/owner/project.git",
            "git+ssh://git@github.com/owner/project.git@",
            "git+file:///absolute/repository",
            "git+file://@v1", "git+https:///repository@v1",
            "git+ftp://example.test/repository@v1", "git+owner/repository@v1",
            "https://github.com/owner/project.git@v1",
        ):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                parse_package(reference)

    def test_cli_style_json_objects_remain_native_dependency_declarations(self):
        declaration = {
            "git": "ssh://git@example.test/repository.git", "revision": "v1",
            "subdirectory": "dbt/package",
        }
        self.assertEqual(parse_package(json.dumps(declaration)), declaration)

    def test_dictionary_normalization_does_not_mutate_caller_values(self):
        original = {"package": " owner/package ", "version": [" >=1.0 ", "<2.0"]}
        normalized = parse_package(original)
        self.assertEqual(normalized, {"package": "owner/package", "version": [">=1.0", "<2.0"]})
        self.assertEqual(original, {"package": " owner/package ", "version": [" >=1.0 ", "<2.0"]})
        self.assertIsNot(normalized["version"], original["version"])

    def test_git_revision_and_optional_subdirectory_require_strings(self):
        for key in ("revision", "subdirectory"):
            for value in (None, True, 123, [], {}, "", "  "):
                entry = {"git": "https://example.test/repository.git", "revision": "fixed-sha"}
                entry[key] = value
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    parse_package(entry)

    def test_package_versions_and_option_types_are_validated(self):
        entries = [
            {"package": "owner/package", "version": version}
            for version in (None, True, 123, [], ["1", 2], [""])
        ]
        entries.extend([
            {"package": "owner/package", "version": "1", "install_prerelease": "true"},
            {"git": "url", "revision": "fixed", "warn-unpinned": 1},
            {"tarball": "url", "name": True},
            {"git": "url", "revision": "fixed", "unknown": "value"},
            {"git": "url", "revision": "fixed", 1: "value"},
        ])
        for entry in entries:
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                parse_package(entry)
