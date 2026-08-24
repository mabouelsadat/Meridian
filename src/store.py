"""
Persistence layer. Deliberately boring: one SQLite file, two tables.

positions        - current state, one row per source_row_id (the "latest
                    file wins" pointer).
position_history  - append-only audit log of every version we've ever seen
                    for a source_row_id, including which ingestion run
                    (file) produced it. This is what satisfies Meridian's
                    compliance "audit trail back to our system" requirement
                    (field-mapping doc, requirement #1) -- we never lose the
                    prior value, we just stop treating it as current.

Re-run / idempotency behavior (assignment Part 1, point 3):
  - Same source_row_id, identical content              -> UNCHANGED (no-op)
  - Same source_row_id, different content (correction)  -> UPDATED, old
    version preserved in history, current pointer moves to the new value.
    This is a deliberate "latest ingestion run wins" policy per Dana's
    note ("Occasionally a row gets re-exported with a correction -- latest
    file wins"). It is logged loudly in the report, never silent.
  - New source_row_id                                    -> CREATED
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from models import CanonicalPosition

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    source_row_id   TEXT PRIMARY KEY,
    account_id      TEXT NOT NULL,
    account_holder  TEXT,
    fund_name       TEXT NOT NULL,
    share_class     TEXT,
    vintage_year    INTEGER,
    commitment      TEXT NOT NULL,
    nav             TEXT NOT NULL,
    nav_date        TEXT,
    currency        TEXT NOT NULL,
    status          TEXT NOT NULL,
    advisor_email   TEXT,
    last_run_id     TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS position_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_row_id   TEXT NOT NULL,
    run_id          TEXT NOT NULL,
    action          TEXT NOT NULL,  -- CREATED | UPDATED | UNCHANGED
    payload_json    TEXT NOT NULL,
    recorded_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_history_row_id ON position_history(source_row_id);
"""


@dataclass
class UpsertResult:
    action: str  # CREATED | UPDATED | UNCHANGED
    previous: Optional[dict] = None


class PositionStore:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def get(self, source_row_id: str) -> Optional[sqlite3.Row]:
        cur = self.conn.execute(
            "SELECT * FROM positions WHERE source_row_id = ?", (source_row_id,)
        )
        return cur.fetchone()

    def upsert(self, position: CanonicalPosition, run_id: str, recorded_at: str) -> UpsertResult:
        existing = self.get(position.source_row_id)
        payload = position.to_dict()
        payload_json = json.dumps(payload, sort_keys=True)

        if existing is None:
            self.conn.execute(
                """
                INSERT INTO positions
                    (source_row_id, account_id, account_holder, fund_name, share_class,
                     vintage_year, commitment, nav, nav_date, currency, status,
                     advisor_email, last_run_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    position.source_row_id,
                    position.account_id,
                    position.account_holder,
                    position.fund_name,
                    position.share_class,
                    position.vintage_year,
                    str(position.commitment),
                    str(position.nav),
                    position.nav_date,
                    position.currency,
                    position.status,
                    position.advisor_email,
                    run_id,
                    recorded_at,
                ),
            )
            self.conn.execute(
                """
                INSERT INTO position_history
                    (source_row_id, run_id, action, payload_json, recorded_at)
                VALUES (?, ?, 'CREATED', ?, ?)
                """,
                (position.source_row_id, run_id, payload_json, recorded_at),
            )
            self.conn.commit()
            return UpsertResult(action="CREATED")

        existing_dict = {k: existing[k] for k in existing.keys()}
        existing_content = (
            existing_dict["account_id"],
            existing_dict["account_holder"],
            existing_dict["fund_name"],
            existing_dict["share_class"],
            existing_dict["vintage_year"],
            Decimal(existing_dict["commitment"]).quantize(Decimal("0.01")),
            Decimal(existing_dict["nav"]).quantize(Decimal("0.01")),
            existing_dict["nav_date"],
            existing_dict["currency"],
            existing_dict["status"],
            existing_dict["advisor_email"],
        )
        if existing_content == position.content_key():
            # Identical re-delivery: touch nothing except bookkeeping so
            # re-running the exact same file is a true no-op on the data.
            self.conn.execute(
                """
                INSERT INTO position_history
                    (source_row_id, run_id, action, payload_json, recorded_at)
                VALUES (?, ?, 'UNCHANGED', ?, ?)
                """,
                (position.source_row_id, run_id, payload_json, recorded_at),
            )
            self.conn.commit()
            return UpsertResult(action="UNCHANGED")

        # Conflicting re-delivery: content differs. Deliberate policy =
        # latest ingestion run wins, prior version preserved in history.
        self.conn.execute(
            """
            UPDATE positions SET
                account_id = ?, account_holder = ?, fund_name = ?, share_class = ?,
                vintage_year = ?, commitment = ?, nav = ?, nav_date = ?, currency = ?,
                status = ?, advisor_email = ?, last_run_id = ?, updated_at = ?
            WHERE source_row_id = ?
            """,
            (
                position.account_id,
                position.account_holder,
                position.fund_name,
                position.share_class,
                position.vintage_year,
                str(position.commitment),
                str(position.nav),
                position.nav_date,
                position.currency,
                position.status,
                position.advisor_email,
                run_id,
                recorded_at,
                position.source_row_id,
            ),
        )
        self.conn.execute(
            """
            INSERT INTO position_history
                (source_row_id, run_id, action, payload_json, recorded_at)
            VALUES (?, ?, 'UPDATED', ?, ?)
            """,
            (position.source_row_id, run_id, payload_json, recorded_at),
        )
        self.conn.commit()
        return UpsertResult(action="UPDATED", previous=existing_dict)
