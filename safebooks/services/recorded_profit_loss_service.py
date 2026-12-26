"""Compare recorded Sales and Expenses with matching saved coverage."""
from datetime import date
from decimal import Decimal

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_WIDTHS = {"monthly": 1, "quarterly": 3, "annually": 12}
MAX_RECORDED_COVERAGE_MONTHS = max(_WIDTHS.values())


def _period(index):
    year, month = divmod(index, 12)
    return f"{year:04d}-{month + 1:02d}"


def _coverage_label(start, end):
    year, month = divmod(start, 12)
    end_year, end_month = divmod(end, 12)
    if start == end:
        return f"{_MONTHS[month]} {year}"
    if year == end_year:
        return f"{_MONTHS[month]}–{_MONTHS[end_month]} {year}"
    return f"{_MONTHS[month]} {year}–{_MONTHS[end_month]} {end_year}"


def _coverage_window(saved_date, frequency):
    end = saved_date.year * 12 + saved_date.month - 1
    width = _WIDTHS.get(frequency)
    return end - (width or 1) + 1, end, width is not None


def recorded_line_coverage_label(record, line):
    """Describe the exact saved Sales/Expenses coverage for a transaction detail."""
    if str(line.type_code or "").strip().lower() not in {"sales", "expenses"}:
        return ""
    start, end, supported = _coverage_window(
        record.entry_date, line.coverage_frequency or record.frequency or "monthly",
    )
    return _coverage_label(start, end) if supported else ""


def _coverage_groups(observations):
    # Adjacent months remain independent unless saved coverage connects them.
    groups = []
    for item in sorted(observations, key=lambda item: (item["start"], item["end"])):
        if groups and item["start"] <= groups[-1]["end"]:
            group = groups[-1]
            group["end"] = max(group["end"], item["end"])
            group["items"].append(item)
        else:
            groups.append({"start": item["start"], "end": item["end"], "items": [item]})
    return groups


def recorded_comparison_window(selected_date, rows):
    """Find the selected month's connected coverage using saved anchor metadata."""
    _, selected, _ = _coverage_window(selected_date, "monthly")
    observations = [{"start": selected, "end": selected}]
    for row in rows:
        if str(row.get("type_code") or "").strip().lower() not in {"sales", "expenses"}:
            continue
        frequency = row.get("coverage_frequency") or row.get("frequency") or "monthly"
        start, end, supported = _coverage_window(date.fromisoformat(row["entry_date"]), frequency)
        if supported and start < end:
            observations.append({"start": start, "end": end})
    group = next(group for group in _coverage_groups(observations) if group["start"] <= selected <= group["end"])
    start, end = group["start"], group["end"]
    start_year, start_month = divmod(start, 12)
    end_year, end_month = divmod(end, 12)
    return date(start_year, start_month + 1, 1), date(end_year, end_month + 1, 1), _coverage_label(start, end)


def compare_recorded_sales_and_expenses(rows, *, require_both_categories):
    """Calculate each disjoint comparison once over scoped, bounded saved rows.

    A broad saved coverage gathers every overlapping monthly/quarterly component,
    additively. Partial category coverage or crossing legacy anchors is withheld,
    never filled with zero. The worksheet may retain its historical single-category
    display; a profit/loss comparison requires recorded amounts in both categories.
    Tax and supporting amounts are excluded without interpreting their descriptions.
    """
    observations = []
    for row in rows:
        category = str(row.get("type_code") or "").strip().lower()
        if category not in {"sales", "expenses"}:
            continue
        saved_date = date.fromisoformat(row["entry_date"])
        frequency = row.get("coverage_frequency") or row.get("frequency") or "monthly"
        start, end, supported = _coverage_window(saved_date, frequency)
        observations.append({"category": category, "amount": Decimal(row["amount"]),
                             "start": start, "end": end, "supported": supported})

    groups = _coverage_groups(observations)

    periods, total, complete = {}, Decimal("0.00"), True
    for group in groups:
        start, end, items = group["start"], group["end"], group["items"]
        by_category = {
            category: [item for item in items if item["category"] == category]
            for category in ("sales", "expenses")
        }
        basis = {
            category: sum((item["amount"] for item in category_items), Decimal("0.00"))
            for category, category_items in by_category.items()
        }
        reason = ""
        if not all(item["supported"] for item in items):
            reason = "Unsupported saved coverage"
        elif not any(item["start"] == start and item["end"] == end for item in items):
            reason = "Different covered periods"
        else:
            required = set(range(start, end + 1))
            for category, category_items in by_category.items():
                if require_both_categories and not category_items:
                    reason = f"{category.capitalize()} not recorded"
                    break
                covered = {month for item in category_items for month in range(item["start"], item["end"] + 1)}
                if category_items and covered != required:
                    reason = f"Incomplete {category.capitalize()} coverage"
                    break
        net = (basis["sales"] - basis["expenses"]).quantize(Decimal("0.01")) if not reason else None
        if net is None:
            complete = False
        else:
            total += net
        metadata = {"coverage_start": _period(start), "coverage_end": _period(end),
                    "coverage_label": _coverage_label(start, end), "reason": reason,
                    **{
                        f"{category}_basis": None if require_both_categories and not by_category[category]
                        else str(amount.quantize(Decimal("0.01")))
                        for category, amount in basis.items()
                    }}
        for month in {item["end"] for item in items}:
            periods[_period(month)] = {**metadata, "amount": str(net) if month == end and net is not None else None,
                                      "status": "incomplete" if reason else "calculated" if month == end else "covered"}
    return {"periods": periods, "total": str(total.quantize(Decimal("0.01"))) if groups and complete else None}


def _outcome(amount):
    if amount is None:
        return None
    value = Decimal(amount)
    if value > 0:
        return "profit"
    if value < 0:
        return "loss"
    return "break_even"


def build_recorded_profit_loss(rows):
    """Return the recorded result for one client's supplied coverage windows.

    The caller supplies all owned rows needed for the intended comparison. Only
    complete Sales and Expenses coverage can produce a profit/loss outcome. A
    recorded zero is an observation; an absent amount remains unknown. The
    overall result is unavailable if any represented comparison is incomplete.
    """
    result = compare_recorded_sales_and_expenses(rows, require_both_categories=True)
    periods = result["periods"]
    total = result["total"]
    for comparison in periods.values():
        comparison["outcome"] = _outcome(comparison["amount"])

    calculated = [comparison for comparison in periods.values() if comparison["status"] == "calculated"]
    aggregate_basis = {
        field: str(sum((Decimal(comparison[field]) for comparison in calculated), Decimal("0.00")))
        if total is not None else None
        for field in ("sales_basis", "expenses_basis")
    }
    return {
        **result,
        "status": "calculated" if total is not None else "incomplete" if periods else "no_sales_or_expenses",
        "outcome": _outcome(total),
        **aggregate_basis,
    }


def recorded_comparison_rows(record, line_items):
    """Adapt an already loaded entry without fetching or changing its lines."""
    return [
        {
            "entry_date": record.entry_date.isoformat(),
            "type_code": line.type_code,
            "amount": str(line.amount),
            "coverage_frequency": line.coverage_frequency,
            "frequency": record.frequency,
        }
        for line in line_items
    ]


def unavailable_recorded_result(reason, status="unavailable"):
    return {
        "amount": None, "status": status, "outcome": None, "coverage_label": "",
        "sales_basis": None, "expenses_basis": None, "reason": reason,
    }


def recorded_result_summary(result, period=None):
    """Select a covered month or the combined result across supplied periods."""
    if period is None:
        if not result["periods"]:
            return unavailable_recorded_result("No Sales or Expenses recorded", "no_sales_or_expenses")
        return {
            "amount": result["total"], "status": result["status"], "outcome": result["outcome"],
            "coverage_label": "All recorded comparison periods",
            "sales_basis": result["sales_basis"], "expenses_basis": result["expenses_basis"],
            "reason": "" if result["total"] is not None else "Some comparisons have incomplete coverage",
        }

    comparison = result["periods"].get(period)
    if comparison is None:
        # A quarterly/annual amount can cover a month with no saved row of its own.
        comparison = next((item for item in result["periods"].values()
                           if item["coverage_start"] <= period <= item["coverage_end"]), None)
    if comparison is None:
        return unavailable_recorded_result("No Sales or Expenses recorded", "no_sales_or_expenses")

    if period != comparison["coverage_end"]:
        return {
            **comparison, "amount": None, "outcome": None, "status": "covered",
            "sales_basis": None, "expenses_basis": None,
            "reason": "See the ending month for this comparison",
        }
    return comparison


def recorded_entry_profit_loss(record, line_items):
    result = build_recorded_profit_loss(recorded_comparison_rows(record, line_items))
    return recorded_result_summary(result, record.entry_date.strftime("%Y-%m"))
