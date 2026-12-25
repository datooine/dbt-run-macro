"""dbt-native package declarations and disposable, process-safe dependency snapshots."""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from filelock import FileLock
from platformdirs import user_cache_path

SOURCES = ("package", "git", "local", "tarball")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
FIELDS = {
    "package": {"package", "version", "install_prerelease"},
    "git": {"git", "revision", "subdirectory", "warn-unpinned"},
    "local": {"local"},
    "tarball": {"tarball", "name"},
}


def parse_package(value: str | dict) -> dict:
    if isinstance(value, dict):
        entry = value.copy()
    elif isinstance(value, str) and value.strip():
        value = value.strip()
        if value.startswith("{"):
            try:
                entry = json.loads(value)
            except ValueError as exc:
                raise ValueError(f"Invalid package dependency JSON: {exc}") from exc
        elif value.startswith("git+"):
            repository, separator, revision = value[4:].rpartition("@")
            try:
                location = urlsplit(repository)
                valid_url = (
                    location.scheme in {"https", "ssh", "file"}
                    # A URL's username separator alone does not supply a revision.
                    and bool(location.path)
                    and (location.scheme == "file" or bool(location.hostname))
                )
            except ValueError:
                valid_url = False
            if not separator or not revision.strip() or not valid_url:
                raise ValueError(
                    "Use git+https://host/owner/repository.git@revision "
                    "(git+ssh and git+file URLs are also supported)"
                )
            entry = {"git": repository, "revision": revision}
        else:
            name, separator, revision = value.rpartition("@")
            if not separator or not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", name):
                raise ValueError(
                    "Use owner/package@version for dbt Hub, git+https://host/repository.git@revision, "
                    "or a dbt dependency object "
                    'such as {"git":"https://github.com/owner/repo.git","revision":"v1.0.0"}'
                )
            entry = {"package": name, "version": revision}
    else:
        raise ValueError("package must be a versioned Hub/Git reference or a dbt dependency object")
    if not isinstance(entry, dict) or any(not isinstance(key, str) for key in entry):
        raise ValueError("A dependency must be an object with string keys")
    sources = [key for key in SOURCES if key in entry]
    if len(sources) != 1:
        raise ValueError("A dependency must specify exactly one of package, git, local, or tarball")
    source = sources[0]
    if not isinstance(entry[source], str) or not entry[source].strip():
        raise ValueError(f"The dependency {source} must be a nonempty string")
    unknown = set(entry) - FIELDS[source]
    if unknown:
        raise ValueError(f"Unsupported {source} dependency fields: {', '.join(sorted(unknown))}")
    entry[source] = entry[source].strip()
    for required in {"git": ("revision",), "tarball": ("name",)}.get(source, ()):
        if not isinstance(entry.get(required), str) or not entry[required].strip():
            raise ValueError(f"A {source} dependency requires {required} as a nonempty string")
        entry[required] = entry[required].strip()
    if source == "package":
        version = entry.get("version")
        versions = version if isinstance(version, list) else [version]
        if not versions or any(not isinstance(item, str) or not item.strip() for item in versions):
            raise ValueError("A package dependency requires version as a string or list of strings")
        normalized = [item.strip() for item in versions]
        entry["version"] = normalized if isinstance(version, list) else normalized[0]
    if "subdirectory" in entry:
        if not isinstance(entry["subdirectory"], str) or not entry["subdirectory"].strip():
            raise ValueError("A git dependency subdirectory must be a nonempty string")
        entry["subdirectory"] = entry["subdirectory"].strip()
    for flag in ("install_prerelease", "warn-unpinned"):
        if flag in entry and not isinstance(entry[flag], bool):
            raise ValueError(f"The dependency {flag} must be a boolean")
    if source == "local" and not any(marker in entry["local"] for marker in ("{{", "{%", "{#")):
        path = Path(entry["local"]).expanduser().resolve()
        if not (path / "dbt_project.yml").is_file():
            raise ValueError(f"Local dependency has no dbt_project.yml: {path}")
        entry["local"] = str(path)
    return entry


def _installed_names(project: Path) -> list[str]:
    lock = yaml.safe_load((project / "package-lock.yml").read_text(encoding="utf-8"))
    if (
        not isinstance(lock, dict) or not isinstance(lock.get("packages"), list)
        or any(not isinstance(item, dict) for item in lock["packages"])
    ):
        raise RuntimeError("Invalid dbt dependency lock file")
    names = []
    for package in lock["packages"]:
        name = package.get("name")
        if not isinstance(name, str) or not IDENTIFIER.fullmatch(name):
            raise RuntimeError("An installed dependency has an invalid dbt namespace")
        if name in names:
            raise RuntimeError("Different dependency sources resolve to the same dbt namespace")
        metadata = yaml.safe_load(
            (project / "dbt_packages" / name / "dbt_project.yml").read_text(encoding="utf-8")
        )
        if not isinstance(metadata, dict) or metadata.get("name") != name:
            raise RuntimeError("Installed package metadata does not match the dependency lock file")
        names.append(name)
    return names


def cache_root() -> Path:
    override = os.environ.get("DBT_RUN_MACRO_CACHE_DIR")
    return Path(override).expanduser().resolve() if override else user_cache_path("dbt-run-macro")


def _copy_packages(source: Path, destination: Path):
    shutil.copytree(
        source, destination,
        ignore=shutil.ignore_patterns(".git", ".venv", "target", "logs", "dbt_packages"),
    )


def _declaration_key(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True)


def _prepare_entries(entries: list[dict]) -> list[dict]:
    if not isinstance(entries, list):
        raise ValueError("Dependencies must be a list of package declarations")
    unique = {}
    sources = {}
    for raw in entries:
        entry = parse_package(raw)
        key = _declaration_key(entry)
        source = next(name for name in SOURCES if name in entry)
        identity = (source, entry[source], entry.get("subdirectory"))
        if identity in sources and sources[identity] != key:
            raise ValueError("Conflicting declarations for the same dependency source")
        sources[identity] = key
        unique.setdefault(key, entry)
    return list(unique.values())


def resolve(
    project: Path, entries: list[dict], versions: dict, run_dbt, no_cache: bool,
    *, vars: str = "{}",
) -> list[str]:
    unique = _prepare_entries(entries)
    if not unique:
        return []
    if not isinstance(vars, str):
        raise ValueError("Dependency vars must be serialized YAML/JSON text")
    if no_cache or any("local" in entry for entry in unique):
        run_dbt("deps")
        return _installed_names(project)
    return _resolve_with_cache_fallback(project, unique, versions, run_dbt, vars)


def _resolve_with_cache_fallback(
    project: Path, entries: list[dict], versions: dict, run_dbt, variables: str,
) -> list[str]:
    try:
        return _resolve_cached(project, entries, versions, run_dbt, variables)
    except OSError as exc:
        print(f"Dependency cache unavailable; resolving without it: {exc}", file=sys.stderr)
        try:
            # A snapshot write may fail after dependency installation has succeeded.
            return _installed_names(project)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError):
            run_dbt("deps")
            return _installed_names(project)


def _resolve_cached(
    project: Path, entries: list[dict], versions: dict, run_dbt, variables: str,
) -> list[str]:
    identity = json.dumps({
        "format": 3, "packages": sorted(entries, key=_declaration_key), "versions": versions,
        "vars_sha256": hashlib.sha256(variables.encode("utf-8")).hexdigest(),
    }, sort_keys=True)
    request_key = hashlib.sha256(identity.encode()).hexdigest()
    root = cache_root()
    for directory in ("locks", "index", "entries"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    with FileLock(root / "locks" / f"{request_key}.lock"):
        index = root / "index" / f"{request_key}.json"
        try:
            record = json.loads(index.read_text(encoding="utf-8"))
            content_key = record["snapshot"]
            if not re.fullmatch(r"[a-f0-9]{64}", content_key):
                raise ValueError("Invalid dependency cache snapshot")
            snapshot = root / "entries" / content_key
            lock_text = (snapshot / "package-lock.yml").read_bytes()
            expected = hashlib.sha256(identity.encode() + b"\0" + lock_text).hexdigest()
            if content_key != expected:
                raise ValueError("Dependency cache lock digest mismatch")
            shutil.copyfile(snapshot / "package-lock.yml", project / "package-lock.yml")
            _copy_packages(snapshot / "dbt_packages", project / "dbt_packages")
            names = _installed_names(project)
            print("Using cached dbt dependencies", file=sys.stderr)
            return names
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError):
            # A cache is disposable; never reuse partially restored dependency trees.
            shutil.rmtree(project / "dbt_packages", ignore_errors=True)
            (project / "package-lock.yml").unlink(missing_ok=True)

        run_dbt("deps")
        names = _installed_names(project)
        lock_path = project / "package-lock.yml"
        lock = yaml.safe_load(lock_path.read_text(encoding="utf-8"))
        if any("local" in item for item in lock["packages"]):
            # Local dependencies (including transitive ones) may change without a new revision.
            return names
        content_key = hashlib.sha256(identity.encode() + b"\0" + lock_path.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="staging-", dir=root / "entries") as temporary:
            staging = Path(temporary) / "snapshot"
            staging.mkdir()
            shutil.copyfile(lock_path, staging / "package-lock.yml")
            _copy_packages(project / "dbt_packages", staging / "dbt_packages")
            destination = root / "entries" / content_key
            if destination.exists():
                shutil.rmtree(destination)
            os.replace(staging, destination)
        # Only publish an index after the full snapshot has been installed.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=root / "index", delete=False,
        ) as stream:
            temporary_index = Path(stream.name)
            json.dump({"snapshot": content_key}, stream)
        try:
            os.replace(temporary_index, index)
        finally:
            temporary_index.unlink(missing_ok=True)
        return names
