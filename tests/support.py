import json
import os
import shutil
import subprocess
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "tiny_package"
GUARD = Path(__file__).parent / "offline_guard"
LOCAL_SOURCE = {"local": str(FIXTURE.resolve())}
LOCAL = json.dumps(LOCAL_SOURCE)
SECOND_FIXTURE = FIXTURE.parent / "second_package"
SECOND_SOURCE = {"local": str(SECOND_FIXTURE.resolve())}


def binding(name, *, alias=None, package=None):
    result = {"name": name, "package": LOCAL_SOURCE if package is None else package}
    if alias is not None:
        result["alias"] = alias
    return result


def offline_environment(root: Path) -> dict:
    return {
        "DBT_RUN_MACRO_TEST_OFFLINE": "1",
        "DBT_RUN_MACRO_TEST_ATTEMPTS": str(root / "offline-attempts.txt"),
        "DBT_RUN_MACRO_CACHE_DIR": str(root / "cache"),
        "XDG_CACHE_HOME": str(root / "native-cache"),
        "GOOGLE_APPLICATION_CREDENTIALS": str(root / "absent-google-credentials.json"),
        "CLOUDSDK_CONFIG": str(root / "empty-cloud-sdk-config"),
        "GCE_METADATA_DISABLED": "true",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(GUARD.resolve()), os.environ.get("PYTHONPATH")])),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def git_package(root: Path, *, subdirectory=None, checkout_name="git-fixture") -> str:
    checkout = root / checkout_name
    destination = checkout / subdirectory if subdirectory else checkout
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURE, destination)
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    for command in (
        ["init", "-b", "main"], ["config", "user.name", "Fixture"],
        ["config", "user.email", "fixture@example.test"], ["add", "."],
        ["commit", "-m", "Fixture macros"],
    ):
        subprocess.run(["git", *command], cwd=checkout, env=env, check=True, capture_output=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, env=env).decode().strip()
    entry = {"git": checkout.as_uri(), "revision": revision}
    if subdirectory:
        entry["subdirectory"] = subdirectory
    return json.dumps(entry)
