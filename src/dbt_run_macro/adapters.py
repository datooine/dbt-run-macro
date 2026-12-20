"""Adapter-specific offline profiles and identifier parsing (internal)."""

import re
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution, version
from typing import Callable

from packaging.specifiers import SpecifierSet

DBT_VERSIONS = SpecifierSet(">=2.0.20,<2.1")


def bigquery_relation(value: str) -> tuple[str, str, str]:
    """Accept a conservative, unambiguous subset of BigQuery table paths."""
    original = value
    if value.startswith("`") and value.endswith("`"):
        value = value[1:-1]
    match = re.fullmatch(
        r"([A-Za-z0-9_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_]*)\."
        r"([A-Za-z_][A-Za-z0-9_-]*(?:\$[0-9]+|@[0-9]+)?)",
        value,
    )
    if not match:
        raise ValueError(
            f"Invalid BigQuery $relation {original!r}: use project.dataset.table, "
            "optionally enclosed in one pair of backticks. Individually quoted parts, "
            "embedded dots, and whitespace are unsupported."
        )
    return match.group(1), match.group(2), match.group(3)


@dataclass(frozen=True)
class Adapter:
    output: dict
    relation: Callable[[str], tuple[str, str, str]]


ADAPTERS = {
    "bigquery": Adapter(
        output={
            "type": "bigquery",
            # Explicit dummy credentials keep compilation independent of caller ADC.
            # --no-introspect prevents the v2 engine from using them for queries.
            "method": "oauth-secrets",
            "project": "dbt-run-macro-offline",
            "dataset": "dbt_run_macro_offline",
            "token": "dbt-run-macro-offline-placeholder",
            "threads": 1,
        },
        relation=bigquery_relation,
    ),
}


def get_adapter(name: str) -> Adapter:
    if not isinstance(name, str) or name not in ADAPTERS:
        raise ValueError(f"Unsupported adapter {name!r}; v0.1 supports bigquery.")
    return ADAPTERS[name]


def runtime_versions(name: str) -> dict[str, str]:
    get_adapter(name)
    try:
        installed = version("dbt")
    except PackageNotFoundError as exc:
        raise ValueError(
            "dbt v2 is not installed. Install dbt-run-macro in the Python "
            "environment running dbt-run-macro."
        ) from exc
    if installed not in DBT_VERSIONS:
        raise ValueError(
            f"Unsupported dbt version {installed}; install dbt {DBT_VERSIONS}."
        )
    # These distributions own the same Python namespace and executable as dbt.
    # pip cannot safely replace files shared by independently installed engines.
    for conflicting in ("dbt-core", "dbt-oss"):
        try:
            distribution(conflicting)
        except PackageNotFoundError:
            continue
        raise ValueError(
            f"{conflicting} and dbt share a Python namespace. Install dbt-run-macro "
            "in a clean virtual environment without other dbt engines."
        )
    # Adapter implementations are bundled with v2, so the engine versions them.
    return {"dbt": installed, "adapter": name}
