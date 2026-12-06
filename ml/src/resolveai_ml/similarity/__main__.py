"""python -m resolveai_ml.similarity evaluate"""

import sys


def cli(argv: list[str]) -> int:
    if argv == ["evaluate"]:
        from .evaluate import main

        return main()
    print("usage: python -m resolveai_ml.similarity evaluate", file=sys.stderr)
    return 2


sys.exit(cli(sys.argv[1:]))
