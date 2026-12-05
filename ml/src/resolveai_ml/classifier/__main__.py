"""python -m resolveai_ml.classifier train | evaluate | bench <artifact dir>"""

import json
import sys
from pathlib import Path


def cli(argv: list[str]) -> int:
    if argv[:1] == ["train"] and len(argv) == 1:
        from .train import main

        return main()
    if argv[:1] == ["evaluate"] and len(argv) == 1:
        from .heldout import main as evaluate

        return evaluate()
    if argv[:1] == ["bench"] and len(argv) == 2:
        from .artifact import bench

        print(json.dumps(bench(Path(argv[1]))))
        return 0
    print(
        "usage: python -m resolveai_ml.classifier train | evaluate | bench <artifact dir>",
        file=sys.stderr,
    )
    return 2


sys.exit(cli(sys.argv[1:]))
