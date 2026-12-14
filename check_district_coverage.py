"""Stop the refresh before publishing if the all-district table lost districts.

A rolling refresh rebuilds one district and carries the rest forward from the
latest retained snapshot. If that snapshot is missing or incomplete, the
combined table would hold fewer districts than the published summary, and the
later steps would overwrite Sheets, the retained snapshots and the public map
with partial data. This check fails the run first.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent


def district_set(frame: pd.DataFrame) -> set[tuple[str, str]]:
    if frame.empty or not {"state", "district"}.issubset(frame.columns):
        return set()
    pairs = frame[["state", "district"]].dropna().astype(str)
    return {(state.strip().casefold(), district.strip().casefold()) for state, district in pairs.itertuples(index=False)}


def missing_districts(provider_csv: Path, summary_csv: Path) -> list[tuple[str, str]]:
    expected = district_set(pd.read_csv(summary_csv, low_memory=False)) if summary_csv.exists() else set()
    present = district_set(pd.read_csv(provider_csv, low_memory=False, compression="infer"))
    return sorted(expected - present)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider-csv", type=Path, default=ROOT / "outputs" / "requested_district_provider_rows.csv.gz")
    parser.add_argument(
        "--summary-csv", type=Path, default=ROOT / "outputs" / "requested_districts" / "requested_district_summary.csv"
    )
    args = parser.parse_args()
    missing = missing_districts(args.provider_csv, args.summary_csv)
    if missing:
        names = ", ".join(f"{state} / {district}" for state, district in missing)
        print(f"{len(missing)} published districts have no provider rows in this run: {names}")
        print("Stopping before Sheets, snapshots and the map are overwritten. Seed the connectivity-data branch first.")
        sys.exit(1)
    print("Every published district has provider rows.")


if __name__ == "__main__":
    main()
