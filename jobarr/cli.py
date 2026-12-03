"""The `jobarr` command. `jobarr feed <args>` runs the feed command line; with no
subcommand, or an unknown one, it prints what it can do."""

from __future__ import annotations

import sys

USAGE = """usage: jobarr feed <command> [args]

  feed    the job feed: poll, check, discover, export, list, stats (see `jobarr feed -h`)
"""


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "feed":
        from .feed.__main__ import main as feed_main
        return feed_main(args[1:])
    print(USAGE, file=sys.stderr if args and args[0] not in ("-h", "--help") else sys.stdout)
    return 0 if args and args[0] in ("-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
