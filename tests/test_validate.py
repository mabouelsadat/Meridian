import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from models import Severity
from validate import validate_row


def base_row(**overrides):
    row = {
        "source_row_id": "src-1001",
        "account_id": "MC-88213",
        "account_holder": "Halloway Family Trust",
        "fund_name": "North Haven VII",
        "vintage_year": "2019",
        "commitment": "5000000",
        "nav": "4123500.25",
        "nav_date": "2026-03-31",
        "currency": "USD",
        "status": "Active",
        "advisor_email": "k.brennan@meridiancap.example",
    }
    row.update(overrides)
    return row


def codes(issues):
    return {i.code for i in issues}


def test_clean_row_accepted_no_issues():
    position, issues = validate_row(base_row(), 2)
    assert position is not None
    assert issues == []


def test_missing_source_row_id_rejected():
    position, issues = validate_row(base_row(source_row_id=""), 2)
    assert position is None
    assert "MISSING_SOURCE_ROW_ID" in codes(issues)


def test_closed_with_nonzero_nav_rejected():
    position, issues = validate_row(base_row(status="Closed", nav="618450.00"), 2)
    assert position is None
    assert "CLOSED_WITH_NONZERO_NAV" in codes(issues)


def test_closed_with_zero_nav_accepted():
    position, issues = validate_row(base_row(status="Closed", nav="0"), 2)
    assert position is not None
    assert "CLOSED_WITH_NONZERO_NAV" not in codes(issues)


def test_negative_nav_rejected():
    position, issues = validate_row(base_row(nav="-42100.00"), 2)
    assert position is None
    assert "NAV_NEGATIVE" in codes(issues)


def test_blank_commitment_auto_corrected_to_zero_and_warned():
    position, issues = validate_row(base_row(commitment=""), 2)
    assert position is not None
    assert position.commitment == 0.0
    assert "COMMITMENT_BLANK_OR_NON_NUMERIC" in codes(issues)
    warn_issue = [i for i in issues if i.code == "COMMITMENT_BLANK_OR_NON_NUMERIC"][0]
    assert warn_issue.severity == Severity.WARN


def test_non_numeric_commitment_treated_same_as_blank():
    position, issues = validate_row(base_row(commitment="N/A"), 2)
    assert position is not None
    assert position.commitment == 0.0
    assert "COMMITMENT_BLANK_OR_NON_NUMERIC" in codes(issues)


def test_share_class_split_out_of_fund_name():
    position, issues = validate_row(
        base_row(fund_name="Meridian Growth VI - Class A"), 2
    )
    assert position is not None
    assert position.fund_name == "Meridian Growth VI"
    assert position.share_class == "A"
    assert "FUND_NAME_NORMALIZED" in codes(issues)


def test_currency_lowercase_normalized():
    position, issues = validate_row(base_row(currency="usd"), 2)
    assert position is not None
    assert position.currency == "USD"
    assert "CURRENCY_CASE_NORMALIZED" in codes(issues)


def test_currency_blank_rejected_not_defaulted():
    # "Almost always USD" is a frequency statement, not an instruction to
    # default blanks to USD -- and this file has a proven non-USD row
    # (src-1016, EUR), so defaulting would be an unfounded guess.
    position, issues = validate_row(base_row(currency=""), 2)
    assert position is None
    assert "CURRENCY_MISSING" in codes(issues)


def test_currency_non_usd_warned_not_rejected():
    position, issues = validate_row(base_row(currency="EUR"), 2)
    assert position is not None
    assert position.currency == "EUR"
    assert "CURRENCY_NON_USD" in codes(issues)


def test_nav_date_alt_format_normalized():
    position, issues = validate_row(base_row(nav_date="03/31/2026"), 2)
    assert position is not None
    assert position.nav_date == "2026-03-31"
    assert "NAV_DATE_NORMALIZED" in codes(issues)


def test_nav_date_unparseable_rejected():
    position, issues = validate_row(base_row(nav_date="garbage"), 2)
    assert position is None
    assert "NAV_DATE_UNPARSEABLE" in codes(issues)


def test_invalid_status_rejected():
    position, issues = validate_row(base_row(status="Pending"), 2)
    assert position is None
    assert "STATUS_INVALID" in codes(issues)


def test_missing_advisor_email_warns_but_ingests():
    position, issues = validate_row(base_row(advisor_email=""), 2)
    assert position is not None
    assert "ADVISOR_EMAIL_MISSING_OR_INVALID" in codes(issues)
