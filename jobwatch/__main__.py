"""`python -m jobwatch` runs the feed command line, as `python -m jobarr.feed` does."""

import sys

from jobarr.feed.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
