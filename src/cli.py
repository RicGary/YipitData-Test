"""Command-line entry point for local operation.

The CLI is independent from Airflow: the same commands work on a laptop, inside
Docker and during the live review. Airflow will call this module.
"""

import argparse
import shutil
import sys
from pathlib import Path

import duckdb

from src.build.bronze import load_articles
from src.build.silver import build_silver
from src.config import SAMPLES_DIR, bucket_paths
from src.db.connection import connect, initialize_warehouse


def cmd_init(_):
    paths = initialize_warehouse()
    print(f"Bucket:    {paths.root}")
    print(f"Warehouse: {paths.duckdb_path}")
    print("Schemas:   bronze, silver, gold")
    return 0


def cmd_seed(args):
    paths = bucket_paths().ensure()
    pairs = (
        (SAMPLES_DIR / "tech_news.csv", paths.inbox / "tech_news.csv"),
        (SAMPLES_DIR / "company_metadata.json", paths.reference / "company_metadata.json"),
    )
    for source, destination in pairs:
        if not source.exists():
            print(f"missing sample file: {source}", file=sys.stderr)
            return 1
        if destination.exists() and not args.force:
            print(f"skip (exists): {destination}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        print(f"copied: {source.name} -> {destination}")
    return 0


def _database_error(error):
    print(f"error: {error}", file=sys.stderr)
    print(
        "hint: DuckDB is single-writer; disconnect DBeaver (or any other "
        "process holding the database) and retry.",
        file=sys.stderr,
    )
    return 1


def cmd_run(args):
    paths = bucket_paths().ensure()
    files = [Path(args.file)] if args.file else sorted(paths.inbox.glob("*.csv"))
    if not files:
        print(f"no CSV files found in {paths.inbox}")

    for path in files:
        try:
            result = load_articles(path, paths)
        except (FileNotFoundError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        except duckdb.Error as error:
            return _database_error(error)

        print(f"file:          {result['file'].name}")
        print(f"rows read:     {result['rows_read']}")
        print(f"rows inserted: {result['rows_inserted']}")
        print(f"rows skipped:  {result['rows_skipped']}")
        print(f"export:        {result['export_path']}")
        print(f"run id:        {result['run_id']}")

    try:
        silver = build_silver(paths)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"silver rows:   {silver['rows']}")
    print(f"silver export: {silver['export_path']}")
    return 0


def cmd_silver(_):
    try:
        result = build_silver()
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"silver rows:   {result['rows']}")
    print(f"silver export: {result['export_path']}")
    return 0


def cmd_info(_):
    paths = bucket_paths().ensure()
    print(f"Bucket:     {paths.root}")
    state = "exists" if paths.duckdb_path.exists() else "missing"
    print(f"Warehouse:  {paths.duckdb_path} ({state})")

    if paths.duckdb_path.exists():
        connection = connect(paths, read_only=True)
        try:
            schemas = [
                row[0]
                for row in connection.execute(
                    "SELECT DISTINCT schema_name FROM information_schema.schemata "
                    "ORDER BY schema_name"
                ).fetchall()
            ]
            print(f"Schemas:    {', '.join(schemas)}")
        finally:
            connection.close()

    inbox_files = sorted(paths.inbox.glob("*.csv"))
    print(f"Inbox CSVs: {len(inbox_files)}")
    for path in inbox_files:
        print(f"  - {path.name}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="tech-news-pipeline",
        description="Local pipeline for tech-news ARR observations.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser(
        "init", help="create bucket folders and DuckDB schemas"
    )
    init_parser.set_defaults(func=cmd_init)

    seed_parser = subparsers.add_parser(
        "seed", help="copy the sample CSV and metadata into the bucket"
    )
    seed_parser.add_argument(
        "--force", action="store_true", help="overwrite files that already exist"
    )
    seed_parser.set_defaults(func=cmd_seed)

    run_parser = subparsers.add_parser(
        "run", help="ingest inbox CSVs into bronze, then build silver"
    )
    run_parser.add_argument(
        "--file", help="process a specific CSV file instead of the inbox"
    )
    run_parser.set_defaults(func=cmd_run)

    silver_parser = subparsers.add_parser(
        "silver", help="rebuild silver.articles from the existing bronze data"
    )
    silver_parser.set_defaults(func=cmd_silver)

    info_parser = subparsers.add_parser(
        "info", help="show bucket paths, warehouse status and inbox files"
    )
    info_parser.set_defaults(func=cmd_info)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)
