"""Private subprocess entry point; results travel in a file, never through dbt logs."""

import json
import sys
from pathlib import Path

import yaml

from .adapters import get_adapter
from .compatibility import validate_catalog_access
from .dependencies import resolve

PROJECT = "dbt_run_macro_generated"


def execute(workspace: Path, request: dict) -> str:
    # Import only inside the worker: dbt maintains process-global state.
    from dbt.cli.main import dbtRunner

    project = {
        "name": PROJECT, "version": "1.0.0", "config-version": 2, "profile": PROJECT,
        "model-paths": ["models"],
        "packages-install-path": "dbt_packages",
        "target-path": "target",
        "models": {"+enabled": False, PROJECT: {"+enabled": True}},
    }
    profile = {PROJECT: {
        "target": "offline", "outputs": {"offline": get_adapter(request["adapter"]).output},
    }}
    for name, value in (
        ("dbt_project.yml", project), ("profiles.yml", profile),
        ("packages.yml", {"packages": request["packages"]}),
    ):
        (workspace / name).write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")
    common = [
        "--project-dir", str(workspace), "--profiles-dir", str(workspace),
        "--profile", PROJECT, "--target", "offline", "--log-path", str(workspace / "logs"),
        "--no-send-anonymous-usage-stats", "--no-version-check",
        "--use-v2-compatible-package-downloads", "--vars", request["vars"],
    ]
    runner = dbtRunner()

    def run_dbt(command):
        options = [command, *common]
        if command == "compile":
            options.extend([
                "--no-introspect", "--select", "__render", "--threads", "1",
                "--target-path", str(workspace / "target"),
                "--static-analysis", "off", "--no-partial-parse", "--no-manage-state",
                "--write-json",
            ])
        result = runner.invoke(options)
        if not result.success:
            if getattr(result, "exit_code", -1) is None and isinstance(result.exception, ValueError):
                # Native argument parsing can reject otherwise well-formed YAML
                # (for example, an out-of-range integer) before dbt starts.
                raise ValueError(
                    f"Invalid dbt {command} configuration: {result.exception}"
                ) from result.exception
            detail = str(result.exception) if result.exception else "see dbt diagnostics above"
            if result.result is not None and hasattr(result.result, "results"):
                messages = [item.message for item in result.result.results if item.message]
                if messages:
                    detail = "\n".join(messages)
            hint = (
                "\nWarehouse queries and catalog introspection are unsupported. "
                "The underlying dbt error is shown above; no credentials are configured."
            ) if command == "compile" else ""
            raise RuntimeError(f"dbt {command} failed: {detail}{hint}")
        return result

    resolve(
        workspace, request["packages"], request["versions"], run_dbt, request["no_cache"],
        vars=request["vars"],
    )
    (workspace / "models").mkdir()
    (workspace / "models" / "__render.sql").write_text(
        request["template"], encoding="utf-8", newline="",
    )
    if request["dry_run"]:
        for name in (
            "dbt_project.yml", "profiles.yml", "packages.yml", "package-lock.yml",
            "models/__render.sql",
        ):
            path = workspace / name
            if path.exists():
                print(f"\n--- {name} ---\n{path.read_text(encoding='utf-8')}")
        print(f"\n--- dbt --vars ---\n{request['vars']}")
        return ""
    run_dbt("compile")
    # Runner result internals differ across engines. The manifest is a versioned
    # artifact and includes the selected node's complete rendered source.
    try:
        manifest = json.loads((workspace / "target" / "manifest.json").read_text(encoding="utf-8"))
        node = manifest["nodes"][f"model.{PROJECT}.__render"]
        sql = node["compiled_code"]
        if node.get("compiled") is not True or not isinstance(sql, str):
            raise ValueError("The selected node was not compiled")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("dbt did not produce a compiled __render model") from exc
    validate_catalog_access(manifest, node)
    return sql.rstrip() + "\n"


def main() -> int:
    request_path, response_path = map(Path, sys.argv[1:])
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        response = {"sql": execute(request_path.parent, request)}
        status = 0
    except Exception as exc:
        response = {
            "error": str(exc), "kind": "validation" if isinstance(exc, ValueError) else "runtime",
        }
        status = 1
    response_path.write_text(json.dumps(response), encoding="utf-8")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
