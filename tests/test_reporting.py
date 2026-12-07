from __future__ import annotations

import json
import sys

import pandas as pd
import pytest

from conftest import SCENARIOS, provider_frame
import generate_connectivity_history as history
import generate_requested_districts_site as site
import report_requested_district_status as report


def run_report(workspace, monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "report_requested_district_status.py",
        "--source-csv", str(workspace["source_csv"]),
        "--requested-districts-csv", str(workspace["requested_csv"]),
    ])
    report.main()
    return pd.read_csv(workspace["district_root"] / "requested_district_status.csv")


# --- report_requested_district_status.py -------------------------------------

def test_status_classification_covers_every_branch(workspace, monkeypatch):
    df = run_report(workspace, monkeypatch)
    got = {(row.requested_state, row.requested_district): row.status for row in df.itertuples()}
    assert got == {key: spec["expected"] for key, spec in SCENARIOS.items()}


def test_confidence_and_source_counts(workspace, monkeypatch):
    df = run_report(workspace, monkeypatch).set_index("requested_district")
    assert df.loc["Koraput", "confidence_level"] == "high"
    assert df.loc["Rayagada", "confidence_level"] == "medium"
    assert df.loc["Bidar", "confidence_level"] == "low"
    assert df.loc["Dhule", "confidence_level"] == "pending"
    assert df.loc["Valsad", "confidence_level"] == "none"
    # 4 rows per sourced district, blank village excluded, duplicates collapsed.
    assert df.loc["Koraput", "source_row_count"] == 4
    assert df.loc["Koraput", "source_village_count"] == 2
    assert df.loc["Valsad", "source_row_count"] == 0
    assert "Gaya" not in df.index


def test_recency_comes_from_provider_csv(workspace, monkeypatch):
    df = run_report(workspace, monkeypatch).set_index("requested_district")
    assert df.loc["Koraput", "opencellid_data_as_of"] == "2026-11-30T00:00:00Z"
    assert df.loc["Koraput", "ookla_data_as_of"] == "2026-10-01T00:00:00Z"
    # No provider CSV: falls back to the OpenCellID file mtime.
    assert df.loc["Raichur", "opencellid_recency_basis"] == "district_file_mtime"


def test_markdown_and_json_outputs(workspace, monkeypatch):
    run_report(workspace, monkeypatch)
    payload = json.loads((workspace["district_root"] / "requested_district_status.json").read_text())
    assert payload["requested_district_count"] == len(SCENARIOS)
    assert sum(payload["status_counts"].values()) == len(SCENARIOS)
    md = (workspace["district_root"] / "requested_district_status.md").read_text()
    assert f"- Requested districts: {len(SCENARIOS)}" in md
    assert "- Source missing: 1" in md
    assert md.count("| Odisha | Koraput | Odisha | Koraput |") == 1


def test_rerun_archives_previous_outputs(workspace, monkeypatch):
    run_report(workspace, monkeypatch)
    run_report(workspace, monkeypatch)
    archived = list((workspace["root"] / "outputs" / "_archive").rglob("requested_district_status.csv"))
    assert archived, "second run should archive the first status CSV"


def test_missing_required_columns_fail_loudly(workspace, monkeypatch):
    pd.DataFrame([{"requested_state": "Odisha"}]).to_csv(workspace["requested_csv"], index=False)
    with pytest.raises(ValueError, match="Missing required columns"):
        run_report(workspace, monkeypatch)


# --- generate_requested_districts_site.py ------------------------------------

def test_site_builds_from_fixture_status(workspace, monkeypatch):
    run_report(workspace, monkeypatch)
    site.main()
    html = (workspace["site_root"] / "index.html").read_text()
    pages = (workspace["root"] / "docs" / "networkmap" / "index.html").read_text()
    assert html == pages
    for _, district in SCENARIOS:
        assert district in html
    assert "completed_tower_enriched" in html


def test_status_records_count_tower_rows(workspace, monkeypatch):
    status_df = run_report(workspace, monkeypatch)
    summary_df = pd.read_csv(workspace["district_root"] / "requested_district_summary.csv")
    records = {r["requested_district"]: r for r in site.build_status_records(summary_df, status_df)}
    assert records["Koraput"]["tower_rows"] == 3
    assert records["Koraput"]["non_unknown_rows"] == 3
    assert records["Koraput"]["gps_coverage_pct"] == 100.0
    assert records["Bidar"]["tower_rows"] == 0
    assert records["Valsad"]["data_kind"] == "No village-level source rows available"
    assert records["Dhule"]["data_kind"] == "Pending enrichment"


def test_site_features_skip_unknown_providers(workspace, monkeypatch):
    summary_df = pd.read_csv(workspace["district_root"] / "requested_district_summary.csv")
    features = site.load_combined_features(summary_df)
    koraput = [f for f in features if f["properties"]["district"] == "Koraput"]
    assert koraput
    providers = {p["provider"] for f in koraput for p in f["properties"]["available_providers"]}
    assert "Vi" not in providers


# --- generate_connectivity_history.py ----------------------------------------

@pytest.mark.parametrize("value,label", [
    (0.0, "Unknown"), (0.49, "Unknown"), (0.5, "Weak"), (1.49, "Weak"),
    (1.5, "Moderate"), (2.49, "Moderate"), (2.5, "Strong"), (3.0, "Strong"),
])
def test_score_label_thresholds(value, label):
    assert history.score_label(value) == label


def write_retention(root):
    for period, with_towers in [("2026-W47", True), ("2026-W48", False)]:
        target = root / "outputs" / "retention" / "weekly" / period
        target.mkdir(parents=True)
        provider_frame("Odisha", "Koraput", with_towers).to_csv(target / "village_provider_signal_estimate.csv", index=False)
    monthly = root / "outputs" / "retention" / "monthly" / "2026-11"
    monthly.mkdir(parents=True)
    pd.DataFrame([
        {"state": "Odisha", "district": "Koraput", "provider": "Airtel", "coverage_rank_mean": 2.7, "nearest_tower_km_mean": 1.234, "village_count": 5},
        {"state": "Odisha", "district": "Koraput", "provider": "Vi", "coverage_rank_mean": "", "nearest_tower_km_mean": "", "village_count": ""},
    ]).to_csv(monthly / "monthly_district_provider_rollup.csv", index=False)


def test_history_weekly_and_monthly_rollups(workspace):
    write_retention(workspace["root"])
    weekly = {(r["period"], r["provider"]): r for r in history.weekly_rows()}
    assert weekly[("2026-W47", "Airtel")]["strength"] == "Strong"
    assert weekly[("2026-W47", "Airtel")]["nearest_tower_km"] == 1.2
    assert weekly[("2026-W48", "Airtel")]["strength"] == "Unknown"
    assert weekly[("2026-W48", "Airtel")]["nearest_tower_km"] is None

    monthly = {r["provider"]: r for r in history.monthly_rows()}
    assert monthly["Airtel"]["strength"] == "Strong"
    assert monthly["Airtel"]["nearest_tower_km"] == 1.23
    assert monthly["Vi"] == {**monthly["Vi"], "score_rank": 0.0, "strength": "Unknown", "nearest_tower_km": None, "village_count": 0}


def test_history_page_written_with_payload(workspace):
    write_retention(workspace["root"])
    history.main()
    html = (workspace["site_root"] / "history.html").read_text()
    assert html == (workspace["root"] / "docs" / "networkmap" / "history.html").read_text()
    assert '"period": "2026-W47"' in html and '"period": "2026-11"' in html


def test_history_empty_retention_still_renders(workspace):
    history.main()
    html = (workspace["site_root"] / "history.html").read_text()
    assert '{"weekly": [], "monthly": []}' in html
