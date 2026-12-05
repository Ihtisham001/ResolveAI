"""``python -m resolveai_ml.sentiment train | compare``."""

import sys


def cli(argv: list[str]) -> int:
    if argv == ["train"]:
        from .train import main

        return main()
    if argv == ["compare"]:
        from .pretrained import main as compare

        return compare()
    print("usage: python -m resolveai_ml.sentiment train | compare", file=sys.stderr)
    return 2


sys.exit(cli(sys.argv[1:]))
