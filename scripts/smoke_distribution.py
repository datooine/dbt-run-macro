"""Verify an installed distribution from a working directory outside the source tree."""

import argparse
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def smoke_installed():
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "tiny_package"
    with tempfile.TemporaryDirectory(prefix="dbt-run-macro-installed-") as temporary:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["DBT_RUN_MACRO_CACHE_DIR"] = str(Path(temporary) / "cache")
        subprocess.run([
            sys.executable, "-c",
            "from importlib.metadata import distribution, distributions; "
            "from packaging.requirements import Requirement; "
            "from packaging.specifiers import SpecifierSet; "
            "import dbt_run_macro; "
            "package = distribution('dbt-run-macro'); "
            "assert package.metadata['Name'] == 'dbt-run-macro'; "
            "assert dbt_run_macro.__version__ == package.version; "
            "assert distribution('dbt').version in SpecifierSet('>=2.0.20,<2.1'); "
            "installed = {item.metadata['Name'].lower() for item in distributions()}; "
            "assert installed.isdisjoint({'dbt-core', 'dbt-oss', 'dbt-bigquery', 'dbt-adapters', "
            "'dbt-common'}), f'Legacy dbt distributions installed: {installed}'; "
            "assert 'bigquery' in package.metadata.get_all('Provides-Extra', []); "
            "requirements = [Requirement(item) for item in package.requires or ()]; "
            "assert any(item.name == 'dbt' and not item.marker and "
            "item.specifier == SpecifierSet('>=2.0.20,<2.1') for item in requirements); "
            "assert not any(item.name in {'dbt-core', 'dbt-bigquery'} "
            "for item in requirements); "
            "assert any(entry.name == 'dbt-run-macro' and entry.group == 'console_scripts' "
            "for entry in package.entry_points)",
        ], cwd=temporary, env=env, check=True)
        module = subprocess.run(
            [sys.executable, "-m", "dbt_run_macro", "--version"],
            cwd=temporary, env=env, capture_output=True, text=True, check=True,
        )
        if not module.stdout.startswith("dbt-run-macro "):
            raise RuntimeError(f"Unexpected module command version: {module.stdout}")
        console = Path(sys.executable).parent / (
            "dbt-run-macro.exe" if os.name == "nt" else "dbt-run-macro"
        )
        template = Path(temporary) / "model.sql"
        template.write_text(
            "{% if data.enabled %}{{ answer() }}{% else %}SELECT 0{% endif %}\n",
            encoding="utf-8",
        )
        bindings = [{"name": "no_args", "alias": "answer", "package": {"local": str(fixture)}}]
        macros = Path(temporary) / "macros.json"
        macros.write_text(json.dumps(bindings), encoding="utf-8")
        context = Path(temporary) / "context.json"
        context.write_text('{"enabled": true}', encoding="utf-8")
        result = subprocess.run(
            [
                str(console), str(template), "--adapter", "bigquery",
                "--macros", str(macros), "--context", str(context),
            ],
            cwd=temporary, env=env, capture_output=True, text=True, check=False,
        )
        if result.returncode or result.stdout.strip() != "SELECT 42 AS answer":
            raise RuntimeError(f"Installed CLI smoke test failed:\n{result.stderr}\n{result.stdout}")
        subprocess.run([
            sys.executable, "-c", "from dbt_run_macro import render; "
            f"assert render({template.read_text(encoding='utf-8')!r}, {bindings!r}, "
            "'bigquery', context={'enabled': True}).strip() == 'SELECT 42 AS answer'",
        ], cwd=temporary, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    print("Installed dbt v2 runtime, CLI, and Python API passed")


def check_source_examples(artifact: Path):
    expected = {"examples/README.md"}
    for name in ("generate_surrogate_key", "deduplicate", "combined"):
        expected.update(f"examples/{name}.{suffix}" for suffix in ("py", "sh", "sql", "macros.json"))
    expected.update({"examples/deduplicate.context.json", "examples/combined.context.json"})
    with tarfile.open(artifact, "r:gz") as archive:
        paths = {member.name.split("/", 1)[-1] for member in archive.getmembers() if member.isfile()}
    if missing := expected - paths:
        raise RuntimeError(f"Source distribution omits runnable example files: {sorted(missing)}")


def smoke_distributions(directory: Path, constraints: Path | None, environment_root: Path | None):
    artifacts = [*sorted(directory.glob("*.whl")), *sorted(directory.glob("*.tar.gz"))]
    if not any(path.suffix == ".whl" for path in artifacts) or not any(
        path.name.endswith(".tar.gz") for path in artifacts
    ):
        raise ValueError(f"Expected a wheel and source distribution in {directory}")
    if environment_root is not None:
        environment_root.mkdir(parents=True, exist_ok=True)
    for artifact in artifacts:
        if artifact.name.endswith(".tar.gz"):
            check_source_examples(artifact)
        with tempfile.TemporaryDirectory(
            prefix="dbt-run-macro-package-", dir=environment_root,
        ) as temporary:
            environment = Path(temporary).resolve() / "environment"
            subprocess.run([
                "uv", "venv", "--python", sys.executable, str(environment),
            ], check=True)
            python = environment / (
                "Scripts/python.exe" if os.name == "nt" else "bin/python"
            )
            requirement = str(artifact.resolve())
            # The wheel exercises a plain install; the sdist exercises the legacy extra alias.
            if artifact.name.endswith(".tar.gz"):
                requirement += "[bigquery]"
            command = ["uv", "pip", "install", "--python", str(python)]
            if constraints is not None:
                command.extend(["--constraint", str(constraints.resolve())])
            subprocess.run([*command, requirement], check=True)
            print(f"Checking {artifact.name}", flush=True)
            subprocess.run([
                str(python), str(Path(__file__).resolve()),
            ], cwd=temporary, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distribution-dir", type=Path)
    parser.add_argument("--constraints", type=Path)
    parser.add_argument("--environment-root", type=Path)
    options = parser.parse_args()
    if options.distribution_dir is not None:
        smoke_distributions(
            options.distribution_dir, options.constraints, options.environment_root,
        )
    else:
        if options.constraints or options.environment_root:
            parser.error("--constraints and --environment-root require --distribution-dir")
        smoke_installed()


if __name__ == "__main__":
    main()
