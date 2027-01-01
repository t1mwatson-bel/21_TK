"""Validation of manual odds screenshots, never a live price feed."""
from collections import Counter
from decimal import Decimal, InvalidOperation

KNOWN = {"1X2", "total", "handicap", "side_total", "even_total",
         "even_side", "finish_on_deal", "suit", "rank", "exact_quantity",
         "card_counts", "third_card"}
UNVERIFIED = {"finish_on_deal", "exact_quantity"}


def audit_fixture(document):
    """Report source visibility without interpreting bookmaker market IDs."""
    if document.get("live_eligible") is not False:
        raise ValueError("fixture must explicitly prohibit live use")
    rows = document.get("rows", [])
    if not isinstance(rows, list):
        raise ValueError("rows must be a list")
    result = Counter()
    seen = set()
    for row in rows:
        number = row.get("row")
        if number in seen:
            raise ValueError("duplicate observation number")
        seen.add(number)
        market = row.get("market")
        if market not in KNOWN:
            raise ValueError("unknown market classification")
        try:
            price = Decimal(str(row["decimal_odds"]))
        except (InvalidOperation, KeyError) as e:
            raise ValueError("invalid observed decimal price") from e
        if not price.is_finite() or price <= 1:
            raise ValueError("invalid price")
        result["observations"] += 1
        result["market:"+market] += 1
        if row.get("reading") == "visible" and market not in UNVERIFIED:
            result["visibly_labeled"] += 1
        else:
            result["not_verified_for_calculation"] += 1
    return dict(result)


def usable_for_roi(document):
    """Manual screenshot prices NEVER become ROI prices."""
    return False
