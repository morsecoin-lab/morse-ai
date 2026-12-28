"""Command-line entry point for Morse AI."""

from argparse import ArgumentParser
from importlib.metadata import version


def main() -> None:
    parser = ArgumentParser(description="Morse AI news curation tools")
    parser.add_argument("--version", action="version", version=version("morse-ai"))
    parser.parse_args()
    parser.print_help()


if __name__ == "__main__":
    main()
