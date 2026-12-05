"""``python -m resolveai_ml.gold sample | label [--pass N] | import [file] --pass N | report``."""

import argparse
import sys
from pathlib import Path

from . import report, sample, serve
from .ingest import LabelImportError, import_export
from .paths import batch_path, progress_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m resolveai_ml.gold")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sample", help="draw the gold sample and write the labelling batches")
    label = commands.add_parser("label", help="open the labelling page; saves to disk as you go")
    label.add_argument("--pass", dest="pass_no", type=int, choices=(1, 2), default=1)
    label.add_argument("--port", type=int, default=serve.DEFAULT_PORT)
    label.add_argument("--no-browser", action="store_true", help="print the address only")
    importer = commands.add_parser("import", help="import the saved progress or an export")
    importer.add_argument(
        "export", type=Path, nargs="?", help="default: the progress saved by `label`"
    )
    importer.add_argument("--pass", dest="pass_no", type=int, choices=(1, 2), required=True)
    importer.add_argument("--replace", action="store_true", help="overwrite an earlier import")
    commands.add_parser("report", help="write reports/gold/ from the committed labels")
    args = parser.parse_args(argv)

    if args.command == "sample":
        return sample.main()
    if args.command == "report":
        return report.main()
    if args.command == "label":
        return serve.main(args.pass_no, args.port, open_browser=not args.no_browser)
    export = args.export or progress_path(args.pass_no)
    if not export.exists():
        print(f"not imported: {export} does not exist", file=sys.stderr)
        return 1
    if not batch_path(args.pass_no).exists():
        print("warning: no local batch, so notes cannot be checked for quoted ticket text")
    try:
        out = import_export(export, args.pass_no, replace=args.replace)
    except LabelImportError as error:
        print(f"not imported:\n{error}", file=sys.stderr)
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
