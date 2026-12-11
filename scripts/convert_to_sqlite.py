"""
Converts the raw Criteo dataset file in data/raw/ into a single SQLite
database at data/criteo.db, so the 16.5M impressions can be queried with
SQL instead of being held in memory all at once.

The file is streamed in chunks, so peak memory stays bounded.

Usage:
    python scripts/convert_to_sqlite.py
"""
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "criteo.db"
TABLE_NAME = "impressions"
READ_KWARGS = {"sep": "\t"}
CHUNK_SIZE = 500_000
DATA_SUFFIXES = (".csv", ".tsv", ".gz", ".zip")

# Columns the attribution script filters/sorts on.
INDEXES = {
    "uid_timestamp": ("uid", "timestamp"),
    "campaign": ("campaign",),
    "conversion": ("conversion",),
}


def find_data_file() -> Path:
    if not RAW_DIR.exists():
        raise FileNotFoundError(
            f"{RAW_DIR} does not exist. Download the Criteo attribution dataset "
            "and place the file there."
        )
    data_files = sorted(
        f for f in RAW_DIR.iterdir()
        if f.is_file() and f.suffix in DATA_SUFFIXES
    )
    if not data_files:
        raise FileNotFoundError(
            f"No data file ({', '.join(DATA_SUFFIXES)}) found in {RAW_DIR}."
        )
    return data_files[0]


def main():
    source = find_data_file()
    print(f"Reading: {source}")

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    total_rows = 0
    columns: list[str] = []
    with sqlite3.connect(DB_PATH) as conn:
        for i, chunk in enumerate(pd.read_csv(source, chunksize=CHUNK_SIZE, **READ_KWARGS)):
            if i == 0:
                columns = list(chunk.columns)
                print(f"Columns: {columns}")
            chunk.to_sql(
                TABLE_NAME, conn, if_exists="replace" if i == 0 else "append", index=False
            )
            total_rows += len(chunk)
            print(f"  ...{total_rows:,} rows written")

        cur = conn.cursor()
        for name, cols in INDEXES.items():
            if all(c in columns for c in cols):
                cur.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{name} ON {TABLE_NAME}({', '.join(cols)})"
                )
        conn.commit()

    print(f"Wrote {total_rows:,} rows to table '{TABLE_NAME}' in {DB_PATH}")


if __name__ == "__main__":
    main()
