"""Enable `python3 -m explain_me` execution."""

import sys

from .cli import main


if __name__ == "__main__":
    sys.exit(main())
