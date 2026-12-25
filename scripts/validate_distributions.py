"""Check the exact distribution versions and registry before publishing."""

import argparse
import re
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

COMPONENT = r"(?:0|[1-9][0-9]*)"
RELEASE = rf"{COMPONENT}\.{COMPONENT}\.{COMPONENT}"


def validate_distributions(directory: Path, version: str, registry: str) -> list[Path]:
    """Validate package filenames and embedded metadata without installing code."""
    if registry not in {"pypi", "testpypi"}:
        raise ValueError(f"Unknown package registry: {registry}")
    pattern = RELEASE if registry == "pypi" else rf"{RELEASE}\.dev{COMPONENT}"
    if not isinstance(version, str) or re.fullmatch(pattern, version) is None:
        kind = "stable MAJOR.MINOR.PATCH" if registry == "pypi" else "MAJOR.MINOR.PATCH.devN"
        raise ValueError(f"{registry} requires a {kind} version; got {version!r}")
    if not directory.is_dir():
        raise ValueError(f"Distribution directory does not exist: {directory}")
    # uv build writes this marker; artifact upload excludes hidden files.
    artifacts = sorted(path for path in directory.iterdir() if path.name != ".gitignore")
    wheels = [path for path in artifacts if path.name.endswith(".whl")]
    sources = [path for path in artifacts if path.name.endswith(".tar.gz")]
    if not wheels or len(sources) != 1:
        raise ValueError("Expected at least one wheel and exactly one source distribution")
    if any(not path.is_file() or path not in wheels + sources for path in artifacts):
        raise ValueError("The distribution directory must contain only wheels and a source distribution")

    for artifact in artifacts:
        if artifact in wheels:
            if not artifact.name.startswith(f"dbt_run_macro-{version}-"):
                raise ValueError(f"Unexpected wheel {artifact.name}; expected dbt-run-macro=={version}")
            with zipfile.ZipFile(artifact) as archive:
                names = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
                expected = f"dbt_run_macro-{version}.dist-info/METADATA"
                if names != [expected]:
                    raise ValueError(f"Unexpected wheel metadata in {artifact.name}: {names}")
                raw = archive.read(expected)
        else:
            expected_name = f"dbt_run_macro-{version}.tar.gz"
            if artifact.name != expected_name:
                raise ValueError(f"Unexpected source {artifact.name}; expected {expected_name}")
            with tarfile.open(artifact, "r:gz") as archive:
                members = [
                    member for member in archive.getmembers()
                    if member.isfile() and member.name.count("/") == 1
                    and member.name.endswith("/PKG-INFO")
                ]
                expected = f"dbt_run_macro-{version}/PKG-INFO"
                if len(members) != 1 or members[0].name != expected:
                    raise ValueError(f"Missing or unexpected source metadata in {artifact.name}")
                with archive.extractfile(members[0]) as stream:
                    raw = stream.read()
        metadata = BytesParser().parsebytes(raw)
        names = metadata.get_all("Name", [])
        versions = metadata.get_all("Version", [])
        if len(names) != 1 or re.sub(r"[-_.]+", "-", names[0]).lower() != "dbt-run-macro":
            raise ValueError(f"Unexpected distribution name in {artifact.name}: {names}")
        if versions != [version]:
            raise ValueError(f"Unexpected version in {artifact.name}: {versions}; expected {version}")
    return artifacts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--registry", choices=("pypi", "testpypi"), required=True)
    args = parser.parse_args(argv)
    try:
        artifacts = validate_distributions(args.directory, args.version, args.registry)
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"Distribution validation failed: {exc}")
        return 2
    print(f"Validated {len(artifacts)} distributions for dbt-run-macro=={args.version} on {args.registry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
