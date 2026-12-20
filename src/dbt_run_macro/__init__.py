"""Compile SQL/Jinja templates with package macros in a disposable dbt project."""

from importlib.metadata import PackageNotFoundError, version

from .api import render

try:
    __version__ = version("dbt-run-macro")
except PackageNotFoundError:
    __version__ = "0+unknown"

__all__ = ["render"]
