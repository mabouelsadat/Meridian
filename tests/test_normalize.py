import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from normalize import (
    normalize_commitment,
    normalize_currency,
    normalize_fund_name,
    normalize_nav,
    normalize_nav_date,
    normalize_vintage_year,
)


def test_nav_date_already_iso():
    assert normalize_nav_date("2026-03-31") == ("2026-03-31", False, True)


def test_nav_date_slash_unambiguous():
    # day=31 makes this unambiguously MM/DD/YYYY
    assert normalize_nav_date("03/31/2026") == ("2026-03-31", True, True)


def test_nav_date_dash_month_name():
    assert normalize_nav_date("31-Mar-2026") == ("2026-03-31", True, True)


def test_nav_date_genuinely_ambiguous_not_guessed():
    # both day and month <= 12 and different -- refuse to guess
    value, changed, parseable = normalize_nav_date("03/04/2026")
    assert parseable is False
    assert value is None


def test_nav_date_garbage():
    value, changed, parseable = normalize_nav_date("not-a-date")
    assert parseable is False


def test_nav_date_blank():
    assert normalize_nav_date("") == (None, False, False)


def test_currency_lowercase():
    assert normalize_currency("usd") == ("USD", True)


def test_currency_already_upper():
    assert normalize_currency("USD") == ("USD", False)


def test_currency_blank():
    assert normalize_currency("") == (None, False)


def test_currency_invalid():
    assert normalize_currency("US") == (None, False)


def test_fund_name_share_class_split():
    base, cls, changed = normalize_fund_name("Meridian Growth VI - Class A")
    assert base == "Meridian Growth VI"
    assert cls == "A"
    assert changed is True


def test_fund_name_trailing_whitespace():
    base, cls, changed = normalize_fund_name("North Haven VII ")
    assert base == "North Haven VII"
    assert cls is None
    assert changed is True


def test_fund_name_no_change():
    base, cls, changed = normalize_fund_name("Riverview III")
    assert base == "Riverview III"
    assert cls is None
    assert changed is False


def test_commitment_blank():
    value, auto_fixed, was_numeric = normalize_commitment("")
    assert value == 0.0
    assert auto_fixed is True
    assert was_numeric is False


def test_commitment_non_numeric():
    value, auto_fixed, was_numeric = normalize_commitment("N/A")
    assert value == 0.0
    assert auto_fixed is True
    assert was_numeric is False


def test_commitment_normal():
    value, auto_fixed, was_numeric = normalize_commitment("5000000")
    assert value == 5000000.0
    assert auto_fixed is False
    assert was_numeric is True


def test_nav_negative_parses_but_flagged_elsewhere():
    value, parseable = normalize_nav("-42100.00")
    assert value == -42100.0
    assert parseable is True


def test_nav_blank():
    value, parseable = normalize_nav("")
    assert parseable is False


def test_vintage_year_parses():
    assert normalize_vintage_year("2019") == (2019, True)


def test_vintage_year_blank():
    assert normalize_vintage_year("") == (None, False)
