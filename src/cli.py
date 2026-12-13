"""Command-line entry point for local operation.

The CLI is independent from Airflow: the same commands work on a laptop, inside
Docker and during the live review. Airflow will call this module.
"""

import argparse
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from src.build.ai_export import export_ai_articles
from src.build.bronze import load_articles
from src.build.gold import build_gold
from src.build.silver import build_silver
from src.config import SAMPLES_DIR, bucket_paths
from src.db.connection import connect, initialize_warehouse


def cmd_init(_):
    paths = initialize_warehouse()
    print(f"Bucket:    {paths.root}")
    print(f"Warehouse: {paths.duckdb_path}")
    print("Schemas:   bronze, silver, gold, ops")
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


def _unique_path(directory, name):
    candidate = directory / name
    if not candidate.exists():
        return candidate
    path = Path(name)
    return directory / f"{path.stem}_{uuid.uuid4().hex[:8]}{path.suffix}"


def cmd_run(args):
    mode = "full" if args.full else "incremental"
    paths = bucket_paths().ensure()

    if args.file:
        files = [Path(args.file)]
    else:
        files = sorted(paths.processing.glob("*.csv")) + sorted(
            paths.inbox.glob("*.csv")
        )
    if not files:
        print(f"no CSV files found in {paths.inbox}")

    batch_started = datetime.now(timezone.utc)
    archive_dir = paths.archive / batch_started.strftime("%Y-%m-%d_%H-%M-%S")
    processed = []
    failed = []

    for path in files:
        if not path.is_file():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 1

        in_inbox = path.parent.resolve() == paths.inbox.resolve()
        in_processing = path.parent.resolve() == paths.processing.resolve()
        managed = in_inbox or in_processing

        if in_inbox:
            working = _unique_path(paths.processing, path.name)
            shutil.move(str(path), str(working))
            print(f"processing:    {path.name} -> {working.name}")
        else:
            working = path
            if in_processing:
                print(f"processing:    {path.name} (resumed)")

        try:
            result = load_articles(working, paths)
        except FileNotFoundError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        except ValueError as error:
            if not managed:
                print(f"error: {error}", file=sys.stderr)
                return 1
            destination = _unique_path(paths.failed, working.name)
            shutil.move(str(working), str(destination))
            (paths.failed / f"{destination.name}.error.txt").write_text(
                str(error), encoding="utf-8"
            )
            print(f"failed: {destination.name}: {error}")
            failed.append(destination.name)
            continue
        except duckdb.Error as error:
            return _database_error(error)

        print(f"file:          {result['file'].name}")
        print(f"rows read:     {result['rows_read']}")
        print(f"rows inserted: {result['rows_inserted']}")
        print(f"rows skipped:  {result['rows_skipped']}")
        print(f"export:        {result['export_path']}")
        print(f"run id:        {result['run_id']}")
        processed.append((working, managed))

    if failed:
        print(f"failed files:  {len(failed)}")

    try:
        silver = build_silver(paths, mode=mode)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"silver rows:    {silver['rows']}")
    print(f"silver changed: {silver['changed']}")
    print(f"silver export:  {silver['export_path']}")

    try:
        gold = build_gold(paths, mode=mode)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"gold dim_company:  {gold['counts']['gold.dim_company']}")
    print(f"gold dim_article:  {gold['counts']['gold.dim_article']}")
    print(f"gold fact_arr:     {gold['counts']['gold.fact_arr_observation']}")
    print(f"gold unmatched:    {gold['counts']['ops.unmatched_companies']}")
    print(f"gold changed:      {gold['changed']}")

    archived = 0
    for working, managed in processed:
        if not managed:
            continue
        archive_dir.mkdir(parents=True, exist_ok=True)
        destination = _unique_path(archive_dir, working.name)
        shutil.move(str(working), str(destination))
        archived += 1

    if archived:
        print(f"archived:      {archived} file(s) -> {archive_dir}")

    return 0


def cmd_gold(args):
    mode = "full" if args.full else "incremental"
    try:
        result = build_gold(mode=mode)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"gold dim_company:  {result['counts']['gold.dim_company']}")
    print(f"gold dim_article:  {result['counts']['gold.dim_article']}")
    print(f"gold fact_arr:     {result['counts']['gold.fact_arr_observation']}")
    print(f"gold unmatched:    {result['counts']['ops.unmatched_companies']}")
    print(f"gold changed:      {result['changed']}")
    print(f"gold export dir:   {result['exports']['dim_company'].parent}")
    return 0


def cmd_export_ai(_):
    try:
        result = export_ai_articles()
    except duckdb.Error as error:
        return _database_error(error)

    print(f"ai export:      {result['rows']} article(s) -> {result['path']}")
    return 0


def cmd_silver(args):
    mode = "full" if args.full else "incremental"
    try:
        result = build_silver(mode=mode)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        return _database_error(error)

    print(f"silver rows:    {result['rows']}")
    print(f"silver changed: {result['changed']}")
    print(f"silver export:  {result['export_path']}")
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
        "run", help="ingest inbox CSVs into bronze, then build silver and gold"
    )
    run_parser.add_argument(
        "--file", help="process a specific CSV file instead of the inbox"
    )
    run_parser.add_argument(
        "--full",
        action="store_true",
        help="rebuild silver and gold from scratch instead of incrementally",
    )
    run_parser.set_defaults(func=cmd_run)

    silver_parser = subparsers.add_parser(
        "silver", help="build/update silver.articles from existing bronze data"
    )
    silver_parser.add_argument(
        "--full",
        action="store_true",
        help="rebuild the whole silver table instead of incrementally",
    )
    silver_parser.set_defaults(func=cmd_silver)

    gold_parser = subparsers.add_parser(
        "gold", help="build/update gold tables and exports from silver"
    )
    gold_parser.add_argument(
        "--full",
        action="store_true",
        help="rebuild the whole gold model instead of incrementally",
    )
    gold_parser.set_defaults(func=cmd_gold)

    export_ai_parser = subparsers.add_parser(
        "export-ai",
        help="write gold/ai_articles_enriched.csv with embeddings (loads the model)",
    )
    export_ai_parser.set_defaults(func=cmd_export_ai)

    info_parser = subparsers.add_parser(
        "info", help="show bucket paths, warehouse status and inbox files"
    )
    info_parser.set_defaults(func=cmd_info)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)
