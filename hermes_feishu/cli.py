"""Command-line interface.

Exposes the ``hermes-feishu`` console script (see pyproject.toml) and delegates
to ``python -m hermes_feishu`` for the default ``run`` command. Additional
subcommands (e.g. route validation) can be added here as the project grows.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from . import __version__
from .__main__ import main as run_main


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="hermes-feishu",
        description="Hermes -> Feishu bridge for Multica agents.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="Start the bridge (default).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    if args.command in (None, "run"):
        try:
            asyncio.run(run_main())
        except KeyboardInterrupt:
            return 0
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())