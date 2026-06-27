"""Command-line interface: ``gplod build|validate|info``."""
from __future__ import annotations

import argparse
import json
import sys

from .config import WriterConfig
from .metadata import read_geo_lod
from .validate import validate_file
from .writer import write


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="gplod", description="GeoParquet-LOD reference tool")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="promote a vector source into a GP-LOD file")
    b.add_argument("config")
    b.add_argument("input")
    b.add_argument("output")
    b.add_argument("--no-validate", action="store_true")

    v = sub.add_parser("validate", help="check agreement invariants on a GP-LOD file")
    v.add_argument("path")

    i = sub.add_parser("info", help="print the geo_lod metadata of a file")
    i.add_argument("path")

    args = p.parse_args(argv)

    if args.cmd == "build":
        cfg = WriterConfig.from_yaml(args.config)
        res = write(args.input, cfg, args.output, validate=not args.no_validate)
        print(f"wrote {res.path} ({res.n_rows} rows)")
        return 0
    if args.cmd == "validate":
        report = validate_file(args.path)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    if args.cmd == "info":
        print(json.dumps(read_geo_lod(args.path), indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
