"""
Pure, side-effect-free normalization helpers. Each returns
(normalized_value, was_changed: bool) so callers can decide whether to log
an AUTO_CORRECTED issue.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Optional, Tuple

# Formats we've actually seen (or been warned about) from Meridian's legacy
# export system, in addition to plain ISO (YYYY-MM-DD).
_KNOWN_DATE_FORMATS = [
    "%Y-%m-%d",   # 2026-03-31  (ISO, already correct)
    "%m/%d/%Y",   # 03/31/2026
    "%d-%b-%Y",   # 31-Mar-2026
    "%m-%d-%Y",   # 03-31-2026 (not seen yet, but cheap to support)
    "%d/%m/%Y",   # ambiguous with %m/%d/%Y -- listed last, see note below
]

_SHARE_CLASS_RE = re.compile(r"^(?P<base>.*?)\s*-\s*Class\s+(?P<cls>[A-Za-z0-9]+)\s*$")

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")


def normalize_nav_date(raw: str) -> Tuple[Optional[str], bool, bool]:
    """
    Returns (iso_date_or_None, was_changed, is_parseable).

    We deliberately do NOT guess on the DD/MM vs MM/DD ambiguity beyond
    "MM/DD/YYYY", because that's the only slash format Meridian's notes
    plus the sample data actually evidence (e.g. 03/31/2026 -- day=31 makes
    the MM/DD reading unambiguous for this file). If a future file contains
    an actually-ambiguous slash date (day and month both <= 12), we refuse
    to guess -- see the ambiguous-date branch below.
    """
    raw = (raw or "").strip()
    if not raw:
        return None, False, False

    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        # Already ISO. Validate it's a real date.
        try:
            datetime.strptime(raw, "%Y-%m-%d")
            return raw, False, True
        except ValueError:
            return None, False, False

    # Slash format: check for genuine ambiguity before trusting MM/DD/YYYY.
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw)
    if m:
        a, b, _year = int(m.group(1)), int(m.group(2)), m.group(3)
        if a <= 12 and b <= 12 and a != b:
            # Genuinely ambiguous (e.g. 03/04/2026) -- do not guess.
            return None, False, False
        for fmt in ("%m/%d/%Y", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(raw, fmt)
                return dt.strftime("%Y-%m-%d"), True, True
            except ValueError:
                continue
        return None, False, False

    # "31-Mar-2026" style.
    m = re.match(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$", raw)
    if m:
        try:
            dt = datetime.strptime(raw, "%d-%b-%Y")
            return dt.strftime("%Y-%m-%d"), True, True
        except ValueError:
            return None, False, False

    return None, False, False


def normalize_currency(raw: str) -> Tuple[Optional[str], bool]:
    """Uppercase + trim. Returns (normalized_or_None, was_changed)."""
    raw = (raw or "").strip()
    if not raw:
        return None, False
    upper = raw.upper()
    if not _CURRENCY_RE.match(upper):
        return None, False
    return upper, upper != raw


def normalize_fund_name(raw: str) -> Tuple[str, Optional[str], bool]:
    """
    Splits "Fund Name - Class A" into ("Fund Name", "A"). Also trims stray
    whitespace (seen in the sample: "North Haven VII " with a trailing
    space). Returns (fund_name, share_class_or_None, was_changed).
    """
    original = raw or ""
    trimmed = re.sub(r"\s+", " ", original.strip())
    m = _SHARE_CLASS_RE.match(trimmed)
    if m:
        base = re.sub(r"\s+", " ", m.group("base").strip())
        cls = m.group("cls").strip()
        return base, cls, True
    return trimmed, None, (trimmed != original)


def normalize_commitment(raw: str) -> Tuple[Decimal, bool, bool]:
    """
    Returns (value, was_auto_corrected, was_parseable_as_number).
    Blank/non-numeric -> (Decimal('0'), True, False) per Dana's explicit
    instruction: "if it's blank or non-numeric that usually means the fund
    is commitment-free (secondary purchases) -- treat as 0 but flag it".

    Uses Decimal (parsed from the original string, not via float) so
    financial amounts never round-trip through binary floating point.
    """
    raw_stripped = (raw or "").strip()
    if not raw_stripped:
        return Decimal("0"), True, False
    try:
        value = Decimal(raw_stripped.replace(",", ""))
        return value, False, True
    except InvalidOperation:
        return Decimal("0"), True, False


def normalize_nav(raw: str) -> Tuple[Optional[Decimal], bool]:
    """Returns (value_or_None, was_parseable). Decimal, not float -- see
    normalize_commitment for why."""
    raw_stripped = (raw or "").strip()
    if not raw_stripped:
        return None, False
    try:
        return Decimal(raw_stripped.replace(",", "")), True
    except InvalidOperation:
        return None, False


def normalize_vintage_year(raw: str) -> Tuple[Optional[int], bool]:
    raw_stripped = (raw or "").strip()
    if not raw_stripped:
        return None, False
    try:
        return int(raw_stripped), True
    except ValueError:
        return None, False
