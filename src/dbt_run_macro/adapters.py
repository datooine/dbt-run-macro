"""Adapter-specific offline profiles and runtime checks (internal)."""

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution, version

from packaging.specifiers import SpecifierSet

DBT_VERSIONS = SpecifierSet(">=2.0.20,<2.1")


@dataclass(frozen=True)
class Adapter:
    output: dict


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
    ),
    "snowflake": Adapter(
        output={
            "type": "snowflake",
            "account": "dbt-run-macro-offline",
            "user": "dbt_run_macro_offline",
            "password": "dbt-run-macro-offline-placeholder",
            "authenticator": "snowflake",
            "database": "DBT_RUN_MACRO_OFFLINE",
            "schema": "DBT_RUN_MACRO_OFFLINE",
            "warehouse": "DBT_RUN_MACRO_OFFLINE",
            "role": "PUBLIC",
            "threads": 1,
        },
    ),
    "duckdb": Adapter(
        output={
            "type": "duckdb",
            # DuckDB permits run_query even with --no-introspect. The worker
            # writes profiles.yml as a regular file before invoking dbt, so
            # this path can never open a database, including on Windows.
            # Pure SQL compilation does not need a database connection.
            "path": "profiles.yml/dbt_run_macro_offline.duckdb",
            "threads": 1,
        },
    ),
}


def get_adapter(name: str) -> Adapter:
    if not isinstance(name, str) or name not in ADAPTERS:
        raise ValueError(
            f"Unsupported adapter {name!r}; supported adapters: {', '.join(ADAPTERS)}."
        )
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
