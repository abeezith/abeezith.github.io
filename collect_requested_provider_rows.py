"""Create one all-district provider table for Sheets and retention processing.

A rolling refresh rebuilds only one district on the runner, so the other
districts' folders are not on disk. Rows for those districts are carried
forward from the latest retained weekly snapshot, so a single-district
refresh never shrinks the all-district table.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parent
WEEKLY_RETENTION_ROOT = ROOT / "outputs" / "retention" / "weekly"
DISTRICT_KEY = ["state", "district"]


def latest_retained_provider_csv(weekly_root: Path) -> Path | None:
    candidates = sorted(weekly_root.glob("*/village_provider_signal_estimate.csv")) if weekly_root.exists() else []
    return candidates[-1] if candidates else None


def read_previous_rows(path: Path | None) -> pd.DataFrame:
    if path is None or not path.exists():
        return pd.DataFrame()
    frame = pd.read_csv(path, low_memory=False, compression="infer")
    if "snapshot_captured_at_utc" not in frame.columns:
        manifest = path.parent / "manifest.json"
        captured = ""
        if manifest.exists():
            captured = str(json.loads(manifest.read_text(encoding="utf-8")).get("captured_at_utc") or "")
        frame["snapshot_captured_at_utc"] = captured
    return frame


def district_keys(frame: pd.DataFrame) -> pd.Series:
    return frame["state"].astype(str).str.strip().str.casefold() + "|" + frame["district"].astype(str).str.strip().str.casefold()


def combine_with_previous(current: pd.DataFrame, previous: pd.DataFrame) -> pd.DataFrame:
    """Replace refreshed districts' rows and keep every other district's previous rows."""
    if previous.empty or not set(DISTRICT_KEY).issubset(previous.columns):
        return current.copy()
    if current.empty:
        return previous.copy()
    refreshed = set(district_keys(current))
    carried = previous[~district_keys(previous).isin(refreshed)]
    return pd.concat([carried, current], ignore_index=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Combine current requested-district provider estimates.")
    parser.add_argument("--root", type=Path, default=ROOT / "outputs" / "requested_districts")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs" / "requested_district_provider_rows.csv.gz")
    parser.add_argument(
        "--previous-provider-csv",
        type=Path,
        default=None,
        help="All-district provider rows to carry forward. Defaults to the latest retained weekly snapshot.",
    )
    args = parser.parse_args()

    files = sorted(args.root.glob("*/outputs/village_provider_signal_estimate.csv"))
    frames = [pd.read_csv(path, low_memory=False) for path in files]
    if not frames:
        raise FileNotFoundError("No requested-district provider CSV files were found.")
    current = pd.concat(frames, ignore_index=True)
    current["snapshot_captured_at_utc"] = datetime.now(tz=UTC).isoformat().replace("+00:00", "Z")

    previous_path = args.previous_provider_csv or latest_retained_provider_csv(WEEKLY_RETENTION_ROOT)
    previous = read_previous_rows(previous_path)
    combined = combine_with_previous(current, previous)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(args.output, index=False, compression="gzip")
    district_count = combined[DISTRICT_KEY].drop_duplicates().shape[0]
    print(
        f"Wrote {len(combined)} provider rows for {district_count} districts to {args.output} "
        f"({len(files)} refreshed, {len(combined) - len(current)} rows carried forward from {previous_path or 'nothing'})"
    )


if __name__ == "__main__":
    main()
