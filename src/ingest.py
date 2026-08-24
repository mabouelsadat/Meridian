#!/usr/bin/env python3
"""
CLI entrypoint.

    python3 ingest.py <csv_file> [--db PATH] [--report-dir DIR] [--expected-funds N]

Reads a Meridian-style positions CSV, validates + normalizes every row,
resolves in-file duplicate source_row_ids, upserts survivors into a SQLite
store (idempotent across re-runs), and writes a JSON + human-readable
report describing exactly what happened.

Exit code is 0 as long as the file was processed (even if some/all rows
were rejected) -- rejections are data findings, not a program crash. A
non-zero exit means the ingest itself failed (bad path, unreadable CSV,
etc.).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone

from models import Issue, Severity
from store import PositionStore
from validate import validate_row

REQUIRED_HEADERS = {
    "source_row_id",
    "account_id",
    "account_holder",
    "fund_name",
    "vintage_year",
    "commitment",
    "nav",
    "nav_date",
    "currency",
    "status",
    "advisor_email",
}


def compute_run_id(file_path: str, file_bytes: bytes) -> str:
    digest = hashlib.sha256(file_bytes).hexdigest()[:12]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{os.path.basename(file_path)}:{digest}:{ts}"


def compute_file_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def load_rows(csv_path: str):
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        raw_bytes = None  # read separately below for hashing
    with open(csv_path, "rb") as f:
        raw_bytes = f.read()

    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = set(h.strip() for h in (reader.fieldnames or []))
        missing = REQUIRED_HEADERS - headers
        if missing:
            raise ValueError(
                f"CSV is missing required columns: {sorted(missing)}. "
                f"Found columns: {sorted(headers)}"
            )
        rows = []
        for i, row in enumerate(reader, start=2):  # header is line 1
            rows.append((i, row))
    return rows, raw_bytes


def detect_in_file_duplicates(parsed_rows):
    """
    parsed_rows: list of (line_number, raw_row, position_or_None, issues)

    Groups by source_row_id among rows that individually passed validation.
    If a source_row_id appears more than once in the SAME file:
      - identical canonical content across all occurrences -> keep one,
        AUTO_CORRECTED note on the dropped duplicate(s).
      - differing content -> REJECT all occurrences under that id; we have
        no reliable per-row timestamp/sequence to arbitrate which is
        authoritative within a single file (see README / client email for
        the ask: a row-level "as-of"/sequence field would resolve this).
    Returns updated list in the same shape, plus a list of batch-level
    Issues describing what happened.
    """
    by_id = defaultdict(list)
    for idx, entry in enumerate(parsed_rows):
        line_number, raw_row, position, issues = entry
        if position is not None:
            by_id[position.source_row_id].append(idx)

    batch_issues = []
    for source_row_id, idxs in by_id.items():
        if len(idxs) <= 1:
            continue
        contents = {parsed_rows[i][2].content_key() for i in idxs}
        if len(contents) == 1:
            # Exact duplicates: keep the first, drop the rest.
            keep_idx = idxs[0]
            for i in idxs[1:]:
                line_number, raw_row, position, issues = parsed_rows[i]
                issues.append(
                    Issue(
                        code="DUPLICATE_ROW_IN_FILE_IDENTICAL",
                        severity=Severity.AUTO_CORRECTED,
                        field="source_row_id",
                        message=(
                            f"source_row_id {source_row_id!r} appears more than once in "
                            f"this file with identical data (also on line "
                            f"{parsed_rows[keep_idx][0]}); duplicate dropped, single "
                            f"position kept."
                        ),
                    )
                )
                parsed_rows[i] = (line_number, raw_row, None, issues)
            batch_issues.append(
                Issue(
                    code="DUPLICATE_ROW_IN_FILE_IDENTICAL",
                    severity=Severity.AUTO_CORRECTED,
                    field=None,
                    message=f"source_row_id {source_row_id!r}: {len(idxs)} identical rows in file, deduplicated to 1.",
                )
            )
        else:
            lines = [parsed_rows[i][0] for i in idxs]
            for i in idxs:
                line_number, raw_row, position, issues = parsed_rows[i]
                issues.append(
                    Issue(
                        code="DUPLICATE_ROW_IN_FILE_CONFLICTING",
                        severity=Severity.REJECT,
                        field="source_row_id",
                        message=(
                            f"source_row_id {source_row_id!r} appears {len(idxs)} times in "
                            f"this file (lines {lines}) with DIFFERING data. We have no "
                            f"per-row timestamp/sequence to determine which is authoritative "
                            f"-- rejecting all occurrences rather than guessing. Needs "
                            f"manual resolution with Meridian."
                        ),
                    )
                )
                parsed_rows[i] = (line_number, raw_row, None, issues)
            batch_issues.append(
                Issue(
                    code="DUPLICATE_ROW_IN_FILE_CONFLICTING",
                    severity=Severity.REJECT,
                    field=None,
                    message=(
                        f"source_row_id {source_row_id!r}: {len(idxs)} conflicting rows "
                        f"in file (lines {lines}); all rejected pending manual resolution."
                    ),
                )
            )

    return parsed_rows, batch_issues


def check_fund_count(accepted_positions, expected_fund_count):
    fund_names = sorted({p.fund_name for p in accepted_positions})
    issues = []
    if expected_fund_count is not None and len(fund_names) != expected_fund_count:
        issues.append(
            Issue(
                code="FUND_COUNT_MISMATCH",
                severity=Severity.WARN,
                field=None,
                message=(
                    f"Dana's notes say the first batch covers {expected_fund_count} funds, "
                    f"but this file contains {len(fund_names)} distinct fund names: "
                    f"{fund_names}. Worth confirming with Meridian before onboarding "
                    f"(possible typo, e.g. a 'North Haven VI' vs 'North Haven VII' mixup)."
                ),
            )
        )
    return issues, fund_names


def check_account_holder_consistency(accepted_positions):
    holder_by_account = defaultdict(set)
    for p in accepted_positions:
        if p.account_holder:
            holder_by_account[p.account_id].add(p.account_holder)
    issues = []
    for account_id, holders in holder_by_account.items():
        if len(holders) > 1:
            issues.append(
                Issue(
                    code="ACCOUNT_HOLDER_INCONSISTENT",
                    severity=Severity.WARN,
                    field="account_holder",
                    message=(
                        f"account_id {account_id!r} appears with multiple different "
                        f"account_holder values in this file: {sorted(holders)}. "
                        "account_holder is display-only per the field notes, but this "
                        "usually signals an upstream data issue worth a heads-up."
                    ),
                )
            )
    return issues


def run(csv_path: str, db_path: str, report_dir: str, expected_fund_count):
    rows, raw_bytes = load_rows(csv_path)
    run_id = compute_run_id(csv_path, raw_bytes)
    file_hash = compute_file_hash(raw_bytes)
    recorded_at = datetime.now(timezone.utc).isoformat()

    parsed_rows = []
    for line_number, raw_row in rows:
        position, issues = validate_row(raw_row, line_number)
        parsed_rows.append((line_number, raw_row, position, issues))

    parsed_rows, dup_batch_issues = detect_in_file_duplicates(parsed_rows)

    accepted_positions = [p for (_, _, p, _) in parsed_rows if p is not None]

    fund_count_issues, fund_names = check_fund_count(accepted_positions, expected_fund_count)
    holder_issues = check_account_holder_consistency(accepted_positions)
    batch_issues = dup_batch_issues + fund_count_issues + holder_issues

    store = PositionStore(db_path)
    row_reports = []
    action_counts = defaultdict(int)

    for line_number, raw_row, position, issues in parsed_rows:
        row_report = {
            "line_number": line_number,
            "source_row_id": raw_row.get("source_row_id") or None,
            "accepted": position is not None,
            "issues": [i.to_dict() for i in issues],
        }
        if position is not None:
            result = store.upsert(position, run_id=run_id, recorded_at=recorded_at)
            row_report["store_action"] = result.action
            row_report["canonical"] = position.to_dict()
            if result.action == "UPDATED":
                row_report["previous_value"] = {
                    k: result.previous[k]
                    for k in result.previous.keys()
                    if k not in ("last_run_id",)
                }
            action_counts[result.action] += 1
        else:
            row_report["store_action"] = "REJECTED"
            action_counts["REJECTED"] += 1
        row_reports.append(row_report)

    store.close()

    total_rows = len(rows)
    rejected = sum(1 for r in row_reports if not r["accepted"])
    accepted = total_rows - rejected
    warn_rows = sum(
        1 for r in row_reports if any(i["severity"] == "warn" for i in r["issues"])
    )
    auto_fixed_rows = sum(
        1 for r in row_reports if any(i["severity"] == "auto_corrected" for i in r["issues"])
    )

    report = {
        "run_id": run_id,
        "source_file": os.path.abspath(csv_path),
        "file_sha256": file_hash,
        "ingested_at": recorded_at,
        "summary": {
            "total_rows": total_rows,
            "accepted": accepted,
            "rejected": rejected,
            "rows_with_warnings": warn_rows,
            "rows_auto_corrected": auto_fixed_rows,
            "store_actions": dict(action_counts),
            "distinct_funds_accepted": fund_names,
        },
        "batch_findings": [i.to_dict() for i in batch_issues],
        "rows": row_reports,
    }

    os.makedirs(report_dir, exist_ok=True)
    safe_run_id = run_id.replace(":", "_").replace("/", "_")
    json_path = os.path.join(report_dir, f"validation_report_{safe_run_id}.json")
    with open(json_path, "w") as f:
        json.dump(report, f, indent=2, default=str)

    text_path = os.path.join(report_dir, f"validation_report_{safe_run_id}.txt")
    with open(text_path, "w") as f:
        f.write(render_text_report(report))

    return report, json_path, text_path


def render_text_report(report: dict) -> str:
    s = report["summary"]
    lines = []
    lines.append("MERIDIAN CAPITAL — POSITIONS FEED VALIDATION REPORT")
    lines.append("=" * 60)
    lines.append(f"Run ID:        {report['run_id']}")
    lines.append(f"Source file:   {report['source_file']}")
    lines.append(f"File SHA256:   {report['file_sha256']}")
    lines.append(f"Ingested at:   {report['ingested_at']}")
    lines.append("")
    lines.append("SUMMARY")
    lines.append("-" * 60)
    lines.append(f"Total rows:              {s['total_rows']}")
    lines.append(f"Accepted:                {s['accepted']}")
    lines.append(f"Rejected:                {s['rejected']}")
    lines.append(f"Rows with warnings:      {s['rows_with_warnings']}")
    lines.append(f"Rows auto-corrected:     {s['rows_auto_corrected']}")
    lines.append(f"Store actions:           {s['store_actions']}")
    lines.append(f"Distinct funds accepted: {len(s['distinct_funds_accepted'])} -> {s['distinct_funds_accepted']}")
    lines.append("")

    if report["batch_findings"]:
        lines.append("BATCH-LEVEL FINDINGS")
        lines.append("-" * 60)
        for i in report["batch_findings"]:
            lines.append(f"[{i['severity'].upper()}] {i['code']}: {i['message']}")
        lines.append("")

    lines.append("ROW-LEVEL FINDINGS")
    lines.append("-" * 60)
    any_row_issues = False
    for row in report["rows"]:
        if not row["issues"]:
            continue
        any_row_issues = True
        rid = row["source_row_id"] or "(blank)"
        lines.append(f"Line {row['line_number']} | source_row_id={rid} | accepted={row['accepted']} | store_action={row['store_action']}")
        for i in row["issues"]:
            field = f" field={i['field']}" if i["field"] else ""
            lines.append(f"    [{i['severity'].upper()}]{field} {i['code']}: {i['message']}")
    if not any_row_issues:
        lines.append("(no row-level issues)")
    lines.append("")
    return "\n".join(lines)


def _short_reason(message: str) -> str:
    """First sentence of a full issue message -- enough context for a scan,
    full detail stays in the saved report."""
    first = message.split(". ")[0].strip()
    if not first.endswith((".", ")", "!")):
        first += "."
    return first


class _Colors:
    def __init__(self, enabled: bool):
        self.RED = "\033[31m" if enabled else ""
        self.YELLOW = "\033[33m" if enabled else ""
        self.GREEN = "\033[32m" if enabled else ""
        self.CYAN = "\033[36m" if enabled else ""
        self.DIM = "\033[2m" if enabled else ""
        self.BOLD = "\033[1m" if enabled else ""
        self.RESET = "\033[0m" if enabled else ""


def render_console_summary(report: dict, color: bool = True) -> str:
    """
    Short, scannable console output: what needs action first, grouped by
    severity, with a pointer to the full per-row report for detail. The
    saved .txt/.json reports still carry every issue on every row --
    this is the "read it in ten seconds" view.
    """
    c = _Colors(color)
    s = report["summary"]
    lines = []

    lines.append(f"{c.BOLD}Meridian positions feed — validation{c.RESET}")
    lines.append(f"{c.DIM}{os.path.basename(report['source_file'])} · run {report['run_id'].split(':')[1]} · {report['ingested_at']}{c.RESET}")
    lines.append("")

    lines.append(
        f"  {s['total_rows']} rows  →  "
        f"{c.GREEN}{s['accepted']} accepted{c.RESET} · "
        f"{c.RED}{s['rejected']} rejected{c.RESET} · "
        f"{c.YELLOW}{s['rows_with_warnings']} warned{c.RESET} · "
        f"{c.DIM}{s['rows_auto_corrected']} auto-corrected{c.RESET}"
    )
    lines.append("")

    rejected_rows = [r for r in report["rows"] if not r["accepted"]]
    if rejected_rows:
        lines.append(f"{c.RED}{c.BOLD}REJECTED — needs action from Meridian ({len(rejected_rows)}){c.RESET}")
        for r in rejected_rows:
            rid = r["source_row_id"] or "(blank)"
            reject_issues = [i for i in r["issues"] if i["severity"] == "reject"]
            reason = _short_reason(reject_issues[0]["message"]) if reject_issues else "rejected"
            lines.append(f"  line {r['line_number']:<3} {rid:<10} {reason}")
        lines.append("")

    warn_rows = [
        r for r in report["rows"]
        if r["accepted"] and any(i["severity"] == "warn" for i in r["issues"])
    ]
    if warn_rows:
        lines.append(f"{c.YELLOW}{c.BOLD}WARNINGS — ingested but flagged ({len(warn_rows)}){c.RESET}")
        for r in warn_rows:
            rid = r["source_row_id"] or "(blank)"
            warn_issues = [i for i in r["issues"] if i["severity"] == "warn"]
            reason = _short_reason(warn_issues[0]["message"])
            lines.append(f"  line {r['line_number']:<3} {rid:<10} {reason}")
        lines.append("")

    reject_batch = [b for b in report["batch_findings"] if b["severity"] == "reject"]
    warn_batch = [b for b in report["batch_findings"] if b["severity"] != "reject"]
    if warn_batch:
        lines.append(f"{c.YELLOW}{c.BOLD}BATCH FINDINGS{c.RESET}")
        for b in warn_batch:
            lines.append(f"  {_short_reason(b['message'])}")
        lines.append("")

    auto_rows = [r for r in report["rows"] if any(i["severity"] == "auto_corrected" for i in r["issues"])]
    if auto_rows:
        by_code = defaultdict(int)
        for r in auto_rows:
            for i in r["issues"]:
                if i["severity"] == "auto_corrected":
                    by_code[i["code"]] += 1
        label = {
            "NAV_DATE_NORMALIZED": "nav_date normalized to ISO",
            "FUND_NAME_NORMALIZED": "fund_name normalized (share class split / whitespace)",
            "CURRENCY_CASE_NORMALIZED": "currency case normalized",
            "DUPLICATE_ROW_IN_FILE_IDENTICAL": "exact duplicate row dropped",
        }
        lines.append(f"{c.DIM}{c.BOLD}AUTO-CORRECTED — no action needed ({len(auto_rows)} rows){c.RESET}")
        for code, count in sorted(by_code.items(), key=lambda x: -x[1]):
            lines.append(f"{c.DIM}  · {count}x {label.get(code, code)}{c.RESET}")
        lines.append("")

    if not rejected_rows and not warn_rows and not report["batch_findings"]:
        lines.append(f"{c.GREEN}Clean run — no issues.{c.RESET}")
        lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Ingest & validate a Meridian positions feed.")
    parser.add_argument("csv_file", help="Path to the positions CSV file.")
    parser.add_argument(
        "--db",
        default=os.path.join(os.path.dirname(__file__), "..", "data", "positions.db"),
        help="Path to the SQLite store (created if missing). Default: ../data/positions.db",
    )
    parser.add_argument(
        "--report-dir",
        default=os.path.join(os.path.dirname(__file__), "..", "reports"),
        help="Directory to write the JSON + text validation reports. Default: ../reports",
    )
    parser.add_argument(
        "--expected-funds",
        type=int,
        default=5,
        help="Expected distinct fund count for this batch (per Dana's notes: 'the five funds in this sample'). Set to 0 to disable this check.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print the full per-row detail report to the console instead of the short summary (same content as the saved .txt report).",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors in console output (auto-disabled when not a terminal, e.g. when piping to a file).",
    )
    args = parser.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)

    expected = args.expected_funds if args.expected_funds > 0 else None

    try:
        report, json_path, text_path = run(args.csv_file, args.db, args.report_dir, expected)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    if args.verbose:
        print(render_text_report(report))
    else:
        color = sys.stdout.isatty() and not args.no_color
        print(render_console_summary(report, color=color))

    print(f"Full JSON report: {json_path}")
    print(f"Full text report: {text_path}")


if __name__ == "__main__":
    main()
