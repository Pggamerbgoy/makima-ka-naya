"""
Makima v2 — Package CLI entrypoint.
Allows running: python -m makima <command>
"""

import sys
from makima.cli.main import cli_main

if __name__ == "__main__":
    sys.exit(cli_main())
