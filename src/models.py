"""
Canonical data model for Liquidity Hub positions, and the shapes used to
report validation findings back to the caller / client.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from decimal import Decimal
from enum import Enum
from typing import Optional


class Severity(str, Enum):
    """
    How a finding affects the record.

    REJECT        - record is NOT ingested. Something is unsafe/ambiguous
                     enough that guessing would be worse than refusing it.
    WARN          - record IS ingested, but a human should look at it
                     (usually: "we did something reasonable, please confirm
                     at the source").
    AUTO_CORRECTED- record IS ingested, we silently normalized a formatting
                     issue with no business ambiguity (e.g. date format,
                     whitespace, currency case). Still logged for audit,
                     but not something we'd bother a client about.
    """

    REJECT = "reject"
    WARN = "warn"
    AUTO_CORRECTED = "auto_corrected"


class Status(str, Enum):
    ACTIVE = "Active"
    CLOSED = "Closed"


@dataclass
class Issue:
    code: str
    severity: Severity
    field: Optional[str]
    message: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class CanonicalPosition:
    """
    The shape we actually store, after mapping + normalization.
    Field names deliberately differ from the client's CSV headers to make
    clear this is OUR model, derived from THEIR feed (see field-mapping doc).
    """

    source_row_id: str
    account_id: str
    account_holder: str
    fund_name: str
    share_class: Optional[str]
    vintage_year: Optional[int]
    commitment: Decimal
    nav: Decimal
    nav_date: Optional[str]  # ISO 8601 (YYYY-MM-DD)
    currency: str
    status: str
    advisor_email: Optional[str]

    def to_dict(self) -> dict:
        """Decimal isn't JSON-serializable by default; represent financial
        fields as strings so the report/JSON keeps exact precision instead
        of round-tripping through binary float."""
        d = asdict(self)
        d["commitment"] = str(self.commitment)
        d["nav"] = str(self.nav)
        return d

    def content_key(self) -> tuple:
        """
        Everything except source_row_id itself -- used to decide whether two
        rows sharing a source_row_id are actually the same position (safe
        no-op) or a genuine conflicting correction (needs a deliberate
        decision, see store.py).
        """
        return (
            self.account_id,
            self.account_holder,
            self.fund_name,
            self.share_class,
            self.vintage_year,
            self.commitment.quantize(Decimal("0.01")),
            self.nav.quantize(Decimal("0.01")),
            self.nav_date,
            self.currency,
            self.status,
            self.advisor_email,
        )
