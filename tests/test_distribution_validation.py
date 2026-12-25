import contextlib
import io
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from scripts.validate_distributions import main, validate_distributions


class DistributionValidationTests(unittest.TestCase):
    def setUp(self):
        build = Path(__file__).resolve().parents[1] / "build"
        build.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="distribution-validation-", dir=build)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def wheel(self, version, *, metadata_version=None, name="dbt-run-macro"):
        path = self.directory / f"dbt_run_macro-{version}-py3-none-any.whl"
        metadata = f"Name: {name}\nVersion: {metadata_version or version}\n\n"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(f"dbt_run_macro-{version}.dist-info/METADATA", metadata)
        return path

    def source(self, version, *, metadata_version=None):
        path = self.directory / f"dbt_run_macro-{version}.tar.gz"
        metadata = f"Name: dbt-run-macro\nVersion: {metadata_version or version}\n\n".encode()
        with tarfile.open(path, "w:gz") as archive:
            member = tarfile.TarInfo(f"dbt_run_macro-{version}/PKG-INFO")
            member.size = len(metadata)
            archive.addfile(member, io.BytesIO(metadata))
        return path

    def pair(self, version):
        return [self.wheel(version), self.source(version)]

    def test_matching_stable_and_development_distributions_pass_their_registries(self):
        (self.directory / ".gitignore").write_text("*")
        for version, registry in (("0.1.0", "pypi"), ("0.1.1.dev1230002", "testpypi")):
            with self.subTest(version=version):
                paths = self.pair(version)
                self.assertEqual(set(validate_distributions(self.directory, version, registry)), set(paths))
                for path in paths:
                    path.unlink()

    def test_release_retry_rejects_an_old_development_artifact(self):
        self.pair("0.1.0.dev1230001")
        with self.assertRaisesRegex(ValueError, "expected dbt-run-macro==0.1.0"):
            validate_distributions(self.directory, "0.1.0", "pypi")

    def test_registry_rejects_the_wrong_release_kind_even_when_versions_match(self):
        for version, registry in (("0.1.0.dev1230001", "pypi"), ("0.1.0", "testpypi")):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "requires"):
                validate_distributions(self.directory, version, registry)

    def test_embedded_wheel_and_source_versions_must_match_the_plan(self):
        for kind in ("wheel", "source"):
            self.pair("0.1.0")
            getattr(self, kind)("0.1.0", metadata_version="0.1.0.dev1230001")
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "Unexpected version"):
                validate_distributions(self.directory, "0.1.0", "pypi")

    def test_a_renamed_stale_wheel_is_rejected_by_its_internal_metadata_path(self):
        self.source("0.1.0")
        self.wheel("0.1.0.dev1230001").rename(self.directory / "dbt_run_macro-0.1.0-py3-none-any.whl")
        with self.assertRaisesRegex(ValueError, "Unexpected wheel metadata"):
            validate_distributions(self.directory, "0.1.0", "pypi")

    def test_unrelated_package_metadata_is_rejected(self):
        self.pair("0.1.0")
        self.wheel("0.1.0", name="another-package")
        with self.assertRaisesRegex(ValueError, "Unexpected distribution name"):
            validate_distributions(self.directory, "0.1.0", "pypi")

    def test_a_mixed_directory_cannot_publish_stale_extra_wheels(self):
        self.pair("0.1.0")
        self.wheel("0.1.0.dev1230001")
        with self.assertRaisesRegex(ValueError, "Unexpected wheel"):
            validate_distributions(self.directory, "0.1.0", "pypi")

    def test_missing_source_and_unexpected_files_are_rejected(self):
        self.wheel("0.1.0")
        with self.assertRaisesRegex(ValueError, "source distribution"):
            validate_distributions(self.directory, "0.1.0", "pypi")
        self.source("0.1.0")
        (self.directory / "unrelated.txt").write_text("not a distribution")
        with self.assertRaisesRegex(ValueError, "must contain only"):
            validate_distributions(self.directory, "0.1.0", "pypi")

    def test_command_reports_a_failure_without_publishing(self):
        self.pair("0.1.0.dev1230001")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            status = main(["--directory", str(self.directory), "--version", "0.1.0", "--registry", "pypi"])
        self.assertEqual(status, 2)
        self.assertIn("validation failed", output.getvalue())


class PublishWorkflowTests(unittest.TestCase):
    def test_publishers_download_the_build_id_and_validate_before_registry_upload(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/publish.yml"
        jobs = yaml.safe_load(path.read_text())["jobs"]
        build = jobs["build"]
        self.assertEqual(build["outputs"]["artifact_id"], "${{ steps.upload_artifacts.outputs.artifact-id }}")
        upload = next(step for step in build["steps"] if step.get("id") == "upload_artifacts")
        self.assertEqual(upload["uses"], "actions/upload-artifact@v4")
        self.assertIn("${{ github.run_attempt }}", upload["with"]["name"])
        for registry in ("pypi", "testpypi"):
            with self.subTest(registry=registry):
                job = jobs[registry]
                steps = job["steps"]
                download_index = next(i for i, step in enumerate(steps) if step.get("uses") == "actions/download-artifact@v4")
                validation_index = next(i for i, step in enumerate(steps) if "validate_distributions.py" in step.get("run", ""))
                publish_index = next(i for i, step in enumerate(steps) if step.get("uses", "").startswith("pypa/gh-action-pypi-publish@"))
                download = steps[download_index]["with"]
                self.assertNotIn("name", download)
                self.assertEqual(download["artifact-ids"], "${{ needs.build.outputs.artifact_id }}")
                self.assertTrue(download["merge-multiple"])
                self.assertLess(download_index, validation_index)
                self.assertLess(validation_index, publish_index)
                self.assertEqual(steps[validation_index]["env"], {
                    "EXPECTED_VERSION": "${{ needs.build.outputs.version }}", "REGISTRY": registry,
                })
                self.assertEqual(steps[0]["env"]["ARTIFACT_ID"], "${{ needs.build.outputs.artifact_id }}")
                self.assertIn("^[1-9][0-9]*$", steps[0]["run"])
                self.assertEqual(job["permissions"]["contents"], "read")
                self.assertEqual(job["permissions"]["id-token"], "write")
