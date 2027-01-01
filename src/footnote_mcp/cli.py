"""Footnote console entry point."""

import argparse
import json
from importlib.metadata import version

from .infrastructure.health import build_research_debug_report, startup_health_check


class _VersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None) -> None:
        print(version("footnote-mcp"))
        parser.exit(0)


def main() -> None:
    parser = argparse.ArgumentParser(description="footnote MCP server")
    parser.add_argument("--version", nargs=0, action=_VersionAction, help="Print the installed version and exit")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("health", help="Check optional dependencies and cache availability")
    report = commands.add_parser("debug-report", help="Summarize a research run as JSON")
    report.add_argument(
        "input", type=argparse.FileType("r", encoding="utf-8"), help="JSON file or - for stdin"
    )
    args = parser.parse_args()

    if args.command == "health":
        print(json.dumps(startup_health_check(), indent=2))
        return
    if args.command == "debug-report":
        try:
            with args.input as stream:
                payload = json.load(stream)
            if not isinstance(payload, dict) or not isinstance(payload.get("task"), str):
                parser.error("Expected a JSON object with a string task")
            result = build_research_debug_report(**payload)
        except (OSError, TypeError, ValueError, AttributeError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    from .transport.stdio import run

    run()
