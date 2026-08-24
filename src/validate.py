"""
Row-level validation. Each rule is documented with WHY (usually a direct
quote/paraphrase of Dana's field-mapping notes) so the reject/warn/auto-fix
call is defensible, not vibes.

Batch-level checks (things that require seeing the whole file, like
in-file duplicate source_row_id conflicts, or the fund-count mismatch
against what Dana told us to expect) live in ingest.py, since they need
cross-row context this module deliberately doesn't have.
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional, Tuple

from models import CanonicalPosition, Issue, Severity, Status
from normalize import (
    normalize_commitment,
    normalize_currency,
    normalize_fund_name,
    normalize_nav,
    normalize_nav_date,
    normalize_vintage_year,
)

CURRENT_YEAR = datetime.utcnow().year
MIN_SANE_VINTAGE = 1980


def validate_row(raw: Dict[str, str], line_number: int) -> Tuple[Optional[CanonicalPosition], List[Issue]]:
    issues: List[Issue] = []

    # --- source_row_id -----------------------------------------------
    source_row_id = (raw.get("source_row_id") or "").strip()
    if not source_row_id:
        issues.append(
            Issue(
                code="MISSING_SOURCE_ROW_ID",
                severity=Severity.REJECT,
                field="source_row_id",
                message=(
                    "source_row_id is blank. This is the key Meridian's "
                    "compliance team relies on for the audit trail (per "
                    "field-mapping doc, requirement #1); we cannot safely "
                    "ingest, dedupe, or later reconcile a correction "
                    "against a row with no stable identifier."
                ),
            )
        )
        # Can't build a canonical record without a key -- stop here.
        return None, issues

    # --- account fields (pass-through, lightly checked) ---------------
    account_id = (raw.get("account_id") or "").strip()
    if not account_id:
        issues.append(
            Issue(
                code="MISSING_ACCOUNT_ID",
                severity=Severity.REJECT,
                field="account_id",
                message="account_id is blank; cannot attribute this position to any account.",
            )
        )
        return None, issues

    account_holder = (raw.get("account_holder") or "").strip()

    # --- fund_name / share_class --------------------------------------
    raw_fund_name = raw.get("fund_name") or ""
    fund_name, share_class, fund_name_changed = normalize_fund_name(raw_fund_name)
    if not fund_name:
        issues.append(
            Issue(
                code="MISSING_FUND_NAME",
                severity=Severity.REJECT,
                field="fund_name",
                message="fund_name is blank.",
            )
        )
        return None, issues
    if fund_name_changed:
        detail = "trimmed stray whitespace"
        if share_class:
            detail = (
                f'split embedded share class "{share_class}" into the canonical '
                f"share_class field; source format (appended to fund_name) is "
                f"still a supported input -- Dana left this as an open question, "
                f"not an instruction, see email"
            )
        issues.append(
            Issue(
                code="FUND_NAME_NORMALIZED",
                severity=Severity.AUTO_CORRECTED,
                field="fund_name",
                message=f"fund_name normalized: {detail}. Original: {raw_fund_name!r}.",
            )
        )

    # --- vintage_year ---------------------------------------------------
    vintage_year, vintage_parseable = normalize_vintage_year(raw.get("vintage_year") or "")
    if raw.get("vintage_year", "").strip() and not vintage_parseable:
        issues.append(
            Issue(
                code="VINTAGE_YEAR_UNPARSEABLE",
                severity=Severity.WARN,
                field="vintage_year",
                message=f"vintage_year {raw.get('vintage_year')!r} is not a whole number; left null.",
            )
        )
    elif vintage_year is not None and not (MIN_SANE_VINTAGE <= vintage_year <= CURRENT_YEAR + 1):
        issues.append(
            Issue(
                code="VINTAGE_YEAR_IMPLAUSIBLE",
                severity=Severity.WARN,
                field="vintage_year",
                message=f"vintage_year {vintage_year} is outside a plausible range ({MIN_SANE_VINTAGE}-{CURRENT_YEAR + 1}); ingested as-is, please confirm.",
            )
        )

    # --- commitment -------------------------------------------------
    commitment, commitment_auto_fixed, commitment_was_numeric = normalize_commitment(
        raw.get("commitment") or ""
    )
    if commitment_auto_fixed:
        raw_commitment_display = raw.get("commitment")
        issues.append(
            Issue(
                code="COMMITMENT_BLANK_OR_NON_NUMERIC",
                severity=Severity.WARN,
                field="commitment",
                message=(
                    f"commitment was {raw_commitment_display!r} (blank/non-numeric). "
                    "Per Dana's notes this usually means a commitment-free secondary "
                    "purchase; auto-corrected to 0 and flagged for Meridian to fix at "
                    "the source."
                ),
            )
        )
    elif commitment_was_numeric and commitment < 0:
        issues.append(
            Issue(
                code="COMMITMENT_NEGATIVE",
                severity=Severity.REJECT,
                field="commitment",
                message=f"commitment is negative ({commitment}); commitment should always be >= 0 per field notes.",
            )
        )

    # --- nav ----------------------------------------------------------
    nav, nav_parseable = normalize_nav(raw.get("nav") or "")
    if not nav_parseable:
        issues.append(
            Issue(
                code="NAV_UNPARSEABLE",
                severity=Severity.REJECT,
                field="nav",
                message=f"nav {raw.get('nav')!r} is missing or not numeric.",
            )
        )
    elif nav < 0:
        issues.append(
            Issue(
                code="NAV_NEGATIVE",
                severity=Severity.REJECT,
                field="nav",
                message=f"nav is negative ({nav}). A position NAV cannot be negative; likely a sign error at the source.",
            )
        )

    # --- nav_date -------------------------------------------------------
    raw_nav_date = raw.get("nav_date") or ""
    nav_date, nav_date_changed, nav_date_parseable = normalize_nav_date(raw_nav_date)
    if not nav_date_parseable:
        issues.append(
            Issue(
                code="NAV_DATE_UNPARSEABLE",
                severity=Severity.REJECT,
                field="nav_date",
                message=f"nav_date {raw_nav_date!r} could not be safely parsed (unknown or ambiguous format).",
            )
        )
    elif nav_date_changed:
        issues.append(
            Issue(
                code="NAV_DATE_NORMALIZED",
                severity=Severity.AUTO_CORRECTED,
                field="nav_date",
                message=f"nav_date normalized from {raw_nav_date!r} to ISO {nav_date!r} (Dana confirmed this is fine on our side).",
            )
        )

    # --- currency -------------------------------------------------------
    raw_currency = raw.get("currency") or ""
    currency, currency_changed = normalize_currency(raw_currency)
    if currency is None:
        if not raw_currency.strip():
            issues.append(
                Issue(
                    code="CURRENCY_MISSING",
                    severity=Severity.REJECT,
                    field="currency",
                    message=(
                        "currency is blank. Dana's notes say positions are 'almost "
                        "always USD' -- which is a frequency statement, not an "
                        "instruction to default blanks to USD, and this same file "
                        "contains a non-USD row (src-1016, EUR). Defaulting would be "
                        "a guess with no basis and a real chance of misstating the "
                        "position's currency; rejecting instead."
                    ),
                )
            )
        else:
            issues.append(
                Issue(
                    code="CURRENCY_INVALID",
                    severity=Severity.REJECT,
                    field="currency",
                    message=f"currency {raw_currency!r} is not a recognizable 3-letter ISO 4217 code.",
                )
            )
    else:
        if currency_changed:
            issues.append(
                Issue(
                    code="CURRENCY_CASE_NORMALIZED",
                    severity=Severity.AUTO_CORRECTED,
                    field="currency",
                    message=f"currency normalized from {raw_currency!r} to {currency!r}.",
                )
            )
        if currency != "USD":
            issues.append(
                Issue(
                    code="CURRENCY_NON_USD",
                    severity=Severity.WARN,
                    field="currency",
                    message=f"currency is {currency}, not USD. Dana's notes say positions are 'almost always USD' -- confirming FX/display handling is in scope before we treat this as routine.",
                )
            )

    # --- status ---------------------------------------------------------
    raw_status = (raw.get("status") or "").strip()
    status_valid = raw_status in (Status.ACTIVE.value, Status.CLOSED.value)
    if not status_valid:
        issues.append(
            Issue(
                code="STATUS_INVALID",
                severity=Severity.REJECT,
                field="status",
                message=f"status {raw_status!r} is not one of Active/Closed.",
            )
        )

    # --- status vs nav business rule ------------------------------------
    if status_valid and raw_status == Status.CLOSED.value and nav_parseable and nav != 0:
        issues.append(
            Issue(
                code="CLOSED_WITH_NONZERO_NAV",
                severity=Severity.REJECT,
                field="nav",
                message=(
                    f"status is Closed but nav is {nav}, not 0. Per Dana's notes, a "
                    "Closed position should always have NAV 0; anything else is a "
                    "bug on Meridian's side and should be flagged, not ingested."
                ),
            )
        )

    # --- advisor_email ----------------------------------------------
    advisor_email = (raw.get("advisor_email") or "").strip()
    if not advisor_email or "@" not in advisor_email:
        issues.append(
            Issue(
                code="ADVISOR_EMAIL_MISSING_OR_INVALID",
                severity=Severity.WARN,
                field="advisor_email",
                message=f"advisor_email {advisor_email!r} is missing or malformed; advisor notifications for this position won't work until fixed.",
            )
        )

    # --- decide reject vs ingest -----------------------------------
    has_reject = any(i.severity == Severity.REJECT for i in issues)
    if has_reject:
        return None, issues

    position = CanonicalPosition(
        source_row_id=source_row_id,
        account_id=account_id,
        account_holder=account_holder,
        fund_name=fund_name,
        share_class=share_class,
        vintage_year=vintage_year,
        commitment=commitment,
        nav=nav,
        nav_date=nav_date,
        currency=currency,
        status=raw_status,
        advisor_email=advisor_email or None,
    )
    return position, issues
