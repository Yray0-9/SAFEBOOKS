"""Calculate suggested bookkeeping reminders from saved record schedules."""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import F
from django.utils import timezone

from safebooks.models import BookkeeperAccount, Client, FinancialRecord
from safebooks.services.tax_form_frequency_service import standard_tax_form_frequency
from safebooks.services.workload_limits import (
    MAX_RECORDS, MAX_TRANSACTION_DETAILS, WorkloadLimitExceeded, bounded_list,
)


REMINDER_LEAD_DAYS = 5
FREQUENCY_INTERVALS = {
    FinancialRecord.FREQUENCY_MONTHLY: 1,
    FinancialRecord.FREQUENCY_QUARTERLY: 3,
    FinancialRecord.FREQUENCY_ANNUALLY: 12,
}
FIRST_RECORD_YEAR = 2000
LAST_RECORD_YEAR = 2100


@dataclass(frozen=True)
class RecordReminderSchedule:
    client_id: int
    client_name: str
    frequency: str
    previous_record_date: date
    expected_date: date
    reminder_date: date
    notification_stage: str | None


def _record_frequency(type_code, coverage, parent_frequency):
    """Return the saved schedule and whether it supports an automatic suggestion."""
    if str(type_code or "").strip().lower() in {"sales", "expenses"}:
        return coverage or parent_frequency, True

    _, frequency = standard_tax_form_frequency(type_code)
    if frequency is not None:
        return frequency, True

    # Preserve existing schedule-presence semantics for legacy/other details.
    # Their parent frequency alone cannot establish a new recurring reminder.
    return coverage or parent_frequency, False


def _next_expected_date(
    first_month: int, day: int, interval: int, recorded_periods: set[tuple[int, int]], today: date,
) -> date | None:
    current_month = today.year * 12 + today.month - 1
    if first_month < current_month:
        elapsed = current_month - first_month
        first_month += ((elapsed + interval - 1) // interval) * interval

    # Skip already recorded periods and past targets. Record Schedule Status
    # continues to report historical gaps without a backlog of new notices.
    for month_index in range(first_month, (LAST_RECORD_YEAR + 1) * 12, interval):
        year, zero_based_month = divmod(month_index, 12)
        month = zero_based_month + 1
        expected = date(year, month, min(day, monthrange(year, month)[1]))
        if expected >= today and (year, month) not in recorded_periods:
            return expected
    return None


def get_record_reminder_schedules(
    bookkeeper: BookkeeperAccount, *, reference_date: date | None = None,
    client_id: int | None = None, lead_days: int = REMINDER_LEAD_DAYS,
) -> list[RecordReminderSchedule]:
    """Return one next unrecorded period per established, owned schedule.

    Only stages "upcoming" and "due" are eligible for a notice on the given
    date. These are suggestions from saved Record Dates, not filing deadlines.
    This read never creates notices, modifies entries, or calculates forecasts.
    The eventual delivery service must persist stage deduplication separately.
    """
    today = timezone.localdate() if reference_date is None else reference_date
    if not FIRST_RECORD_YEAR <= today.year <= LAST_RECORD_YEAR:
        return []

    records = FinancialRecord.objects.filter(
        bookkeeper_id=bookkeeper.pk,
        bookkeeper__status=BookkeeperAccount.STATUS_APPROVED,
        bookkeeper__email_verified=True,
        client__bookkeeper_id=bookkeeper.pk,
        period__client_id=F("client_id"),
        period__year__range=(FIRST_RECORD_YEAR, LAST_RECORD_YEAR),
        period__month__range=(1, 12),
    ).exclude(client__remarks=Client.REMARK_CLOSED)
    if client_id is not None:
        records = records.filter(client_id=client_id)

    # One bounded metadata read avoids per-client queries, credentials, amounts
    # and the extra cost of financial histories/forecast fitting.
    rows = bounded_list(
        records.order_by().values_list(
            "id", "client_id", "client__client_name", "entry_date", "frequency",
            "period__year", "period__month", "line_items__id",
            "line_items__type_code", "line_items__coverage_frequency",
        ),
        MAX_RECORDS + MAX_TRANSACTION_DETAILS, "reminder metadata rows",
    )
    client_names = {}
    latest_anchors = {}
    annual_months = defaultdict(set)
    recorded_periods = defaultdict(set)
    all_entry_periods = defaultdict(set)
    record_ids = set()
    detail_count = 0
    for (
        record_id, owner_client_id, client_name, entry_date, parent_frequency,
        year, month, line_id, type_code, coverage,
    ) in rows:
        record_ids.add(record_id)
        detail_count += int(line_id is not None)
        client_names[owner_client_id] = client_name
        period = (year, month)
        all_entry_periods[owner_client_id].add(period)
        frequency, automatic = _record_frequency(type_code, coverage, parent_frequency)
        if frequency not in FREQUENCY_INTERVALS:
            continue

        key = (owner_client_id, frequency)
        recorded_periods[key].add(period)
        # Future or inconsistent legacy dates may establish saved period
        # presence, but they cannot serve as automatic date anchors.
        if not automatic or entry_date > today or (entry_date.year, entry_date.month) != period:
            continue
        if frequency == FinancialRecord.FREQUENCY_ANNUALLY:
            annual_months[key].add(month)
        anchor = (entry_date, record_id)
        if key not in latest_anchors or anchor > latest_anchors[key]:
            latest_anchors[key] = anchor

    if len(record_ids) > MAX_RECORDS:
        raise WorkloadLimitExceeded(f"Reminder calculation exceeds {MAX_RECORDS:,} records.")
    if detail_count > MAX_TRANSACTION_DETAILS:
        raise WorkloadLimitExceeded(
            f"Reminder calculation exceeds {MAX_TRANSACTION_DETAILS:,} transaction details."
        )

    schedules = []
    for key, (anchor, _) in latest_anchors.items():
        owner_client_id, frequency = key
        # Generate only from established recording schedules. Irregular quarter
        # dates and conflicting annual anchors cannot determine a reliable date.
        if frequency == FinancialRecord.FREQUENCY_QUARTERLY and anchor.month % 3:
            continue
        if frequency == FinancialRecord.FREQUENCY_ANNUALLY and len(annual_months[key]) > 1:
            continue
        interval = FREQUENCY_INTERVALS[frequency]
        first_month = anchor.year * 12 + anchor.month - 1 + interval

        # Monthly presence follows existing Record Schedule Status rules:
        # a saved quarterly/annual form in a month still counts as an entry.
        periods = (
            all_entry_periods[owner_client_id]
            if frequency == FinancialRecord.FREQUENCY_MONTHLY
            else recorded_periods[key]
        )
        expected = _next_expected_date(first_month, anchor.day, interval, periods, today)
        if expected is None:
            continue
        reminder_date = expected - timedelta(days=lead_days)
        stage = "due" if expected == today else ("upcoming" if reminder_date <= today else None)
        schedules.append(RecordReminderSchedule(
            client_id=owner_client_id,
            client_name=client_names[owner_client_id],
            frequency=frequency,
            previous_record_date=anchor,
            expected_date=expected,
            reminder_date=reminder_date,
            notification_stage=stage,
        ))

    return sorted(schedules, key=lambda schedule: (
        schedule.expected_date, schedule.client_id, FREQUENCY_INTERVALS[schedule.frequency],
    ))
