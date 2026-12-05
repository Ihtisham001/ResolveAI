"""``python -m resolveai_ml.gold sample | import <export.json> --pass N [--replace] | report``."""

import argparse
import sys
from pathlib import Path

from . import report, sample
from .ingest import LabelImportError, import_export
from .paths import batch_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m resolveai_ml.gold")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sample", help="draw the gold sample and write the labelling batches")
    importer = commands.add_parser("import", help="import a labelling-page export")
    importer.add_argument("export", type=Path)
    importer.add_argument("--pass", dest="pass_no", type=int, choices=(1, 2), required=True)
    importer.add_argument("--replace", action="store_true", help="overwrite an earlier import")
    commands.add_parser("report", help="write reports/gold/ from the committed labels")
    args = parser.parse_args(argv)

    if args.command == "sample":
        return sample.main()
    if args.command == "report":
        return report.main()
    if not batch_path(args.pass_no).exists():
        print("warning: no local batch, so notes cannot be checked for quoted ticket text")
    try:
        out = import_export(args.export, args.pass_no, replace=args.replace)
    except LabelImportError as error:
        print(f"not imported:\n{error}", file=sys.stderr)
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
