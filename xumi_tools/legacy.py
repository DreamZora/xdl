"""Compatibility names from earlier snapshots. New extensions use the package CLI."""
import runpy


def invoke(name, parser):
    # Only formerly public commands are accepted. Never search for package code
    # or infer a Python module from an unknown tool name.
    if name not in {"iceio", "iceproduct"}:
        parser.error(f"unknown tool {name}")
    try:
        runpy.run_module(f"xumi_tools.{name}", run_name="__main__", alter_sys=True)
    except ModuleNotFoundError as exc:
        parser.error(f"compatibility tool {name} is not installed ({exc.name})")
