"""The public function and private CLI controls."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .adapters import runtime_versions
from .inputs import validate


def render(
    template: str,
    macros: list[dict],
    adapter: str,
    *,
    context: dict | None = None,
) -> str:
    """Compile a SQL/Jinja model using a list of package macro bindings.

    ``template`` is source text, not a file path. Each binding declares ``name``,
    ``package`` (a Hub reference or standard dbt dependency), and optional ``alias``.
    ``context`` is available as ``data`` in the template. Relations and CTE inputs
    are prepared from its singleton descriptors before compilation.
    Invalid inputs raise ValueError; dependency/compilation failures raise RuntimeError.
    dbt diagnostics are written to stderr. No warehouse credentials are required.
    """
    return _render(template, macros, adapter, context=context)


def _render(
    template, macros, adapter, *, context=None,
    dry_run=False, no_cache=False, keep_project=False,
) -> str:
    bindings, data = validate(template, macros, adapter, context)
    versions = runtime_versions(adapter)
    workspace = Path(tempfile.mkdtemp(prefix="dbt-run-macro-"))
    try:
        request = workspace / ".dbt-run-macro-request.json"
        response = workspace / ".dbt-run-macro-response.json"
        request.write_text(json.dumps({
            "macros": bindings, "adapter": adapter, "context": data,
            "template": template, "dry_run": dry_run, "no_cache": no_cache,
            "versions": versions,
        }, allow_nan=False), encoding="utf-8")
        env = os.environ.copy()
        # Source imports and installed imports must execute the same copy of this package.
        source_root = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [source_root, env.get("PYTHONPATH")]))
        env.pop("DBT_USE_COLORS", None)
        env.pop("FORCE_COLOR", None)
        env.update(
            DBT_SEND_ANONYMOUS_USAGE_STATS="false", NO_COLOR="1",
            DBT_DISABLE_VERSION_CHECK="true", DBT_INTROSPECT="false",
            PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
        )
        try:
            process = subprocess.run(
                [sys.executable, "-m", "dbt_run_macro._worker", str(request), str(response)],
                cwd=workspace, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", check=False,
            )
        except OSError as exc:
            raise RuntimeError(f"Could not start the dbt worker: {exc}") from exc
        if process.stdout:
            sys.stderr.write(process.stdout)
        try:
            result = json.loads(response.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                f"dbt worker exited with status {process.returncode} without a valid result"
            ) from exc
        if "error" in result:
            error_type = ValueError if result.get("kind") == "validation" else RuntimeError
            raise error_type(result["error"])
        if process.returncode:
            raise RuntimeError(f"dbt worker exited with status {process.returncode}")
        return result["sql"]
    finally:
        if keep_project:
            print(f"Kept dbt project: {workspace}", file=sys.stderr)
        else:
            shutil.rmtree(workspace, ignore_errors=True)
