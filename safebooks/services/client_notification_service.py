import logging
from decimal import Decimal

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

from safebooks.models import FinancialRecord, Period
from safebooks.services.email_delivery_service import email_count_confirmed, preview_only_email_backend
from safebooks.services.recorded_profit_loss_service import recorded_line_coverage_label


logger = logging.getLogger(__name__)

DEFAULT_EMAIL_LOGO_URL = (
    "https://raw.githubusercontent.com/Yray0-9/FOR_UI/main/static/images/apple-touch-icon.png"
)


def _format_money(value) -> str:
    amount = value if isinstance(value, Decimal) else Decimal(str(value or "0"))
    return f"PHP {amount.quantize(Decimal('0.01')):,.2f}"


def _period_label(record: FinancialRecord) -> str:
    period = getattr(record, "period", None)
    if period:
        month_name = dict(Period.MONTH_CHOICES).get(period.month, str(period.month))
        return f"{month_name} {period.year}"

    if record.entry_date:
        return record.entry_date.strftime("%B %Y")

    return "the selected period"


def client_record_email_skip_reason(record: FinancialRecord) -> str:
    if not getattr(settings, "SAFEBOOKS_CLIENT_RECORD_EMAILS_ENABLED", True):
        return "Client record email notifications are disabled."
    if not getattr(record.bookkeeper, "client_record_email_notifications_enabled", True):
        return "Client email notifications are turned off in Settings."
    if not str(getattr(record.client, "email", "") or "").strip():
        return "Client email is not provided."
    if preview_only_email_backend():
        return "The local email backend does not send emails to inboxes."
    return ""


def _financial_summary_context(period_result, period_label):
    result = period_result or {}
    status = result.get("status")
    outcome = result.get("outcome")
    outcome_styles = {
        "profit": ("Recorded Profit", "#14764e"),
        "loss": ("Recorded Loss", "#b4232f"),
        "break_even": ("Break-even", "#1e3a8a"),
    }
    calculated = status == "calculated" and result.get("amount") is not None and outcome in outcome_styles
    if calculated:
        label, color = outcome_styles[outcome]
        amount = _format_money(result["amount"])
        explanation = "Sales less Expenses. Tax forms appear in the entry details when recorded."
    else:
        label, color, amount = "Profit / Loss unavailable", "#475569", ""
        if status == "covered":
            explanation = "This entry falls within a broader covered period. Contact your bookkeeper for the full-period result."
        elif status == "no_sales_or_expenses":
            explanation = "No Sales or Expenses have been recorded for this period."
        elif status == "incomplete":
            explanation = f"{result.get('reason') or 'Incomplete Sales or Expenses coverage'}. A result requires matching recorded Sales and Expenses."
        else:
            explanation = "The period result was unavailable when this entry was saved. Contact your bookkeeper for the summary."

    return {
        "coverage_label": result.get("coverage_label") or period_label,
        "result_label": label,
        "result_color": color,
        "result_amount": amount,
        "result_explanation": explanation,
        "show_basis": calculated or (status == "incomplete" and any(
            result.get(field) is not None for field in ("sales_basis", "expenses_basis")
        )),
        "sales_formatted": _format_money(result["sales_basis"]) if result.get("sales_basis") is not None else "Not recorded",
        "expenses_formatted": _format_money(result["expenses_basis"]) if result.get("expenses_basis") is not None else "Not recorded",
    }


def send_financial_record_created_email(record: FinancialRecord, *, period_result=None) -> dict:
    skip_reason = client_record_email_skip_reason(record)
    if skip_reason:
        return {"sent": False, "skipped": True, "reason": skip_reason}

    bookkeeper = record.bookkeeper
    client = record.client
    recipient_email = str(client.email).strip()

    bookkeeper_name = (
        str(getattr(bookkeeper, "full_name", "") or "").strip()
        or str(getattr(bookkeeper, "username", "") or "").strip()
        or "your bookkeeper"
    )
    bookkeeper_email = str(getattr(bookkeeper, "email", "") or "").strip()
    client_name = str(getattr(client, "client_name", "") or "Client").strip()
    period_label = _period_label(record)
    summary = _financial_summary_context(period_result, period_label)

    entry_date_formatted = (
        record.entry_date.strftime("%B %d, %Y")
        if record.entry_date
        else "N/A"
    )

    # Financial saves supply a prefetched, ordered snapshot before commit.
    line_items_qs = list(record.line_items.all())
    line_item_count = len(line_items_qs)
    line_items_data = [
        {
            "description": item.description,
            "coverage_label": recorded_line_coverage_label(record, item),
            "type_code": item.type_code,
            "amount": _format_money(item.amount),
        }
        for item in line_items_qs
    ]

    subject = f"SafeBooks record update for {period_label}"

    # Both email formats use the same immutable period snapshot and new-entry details.
    summary_lines = [f"Financial summary — {summary['coverage_label']}"]
    if summary["result_amount"]:
        summary_lines.append(f"{summary['result_label']}: {summary['result_amount']}")
    else:
        summary_lines.append(summary["result_label"])
    if summary["show_basis"]:
        summary_lines.extend([
            f"Recorded Sales: {summary['sales_formatted']}",
            f"Recorded Expenses: {summary['expenses_formatted']}",
        ])
    summary_lines.extend([summary["result_explanation"], "Based on records saved when this entry was added."])
    details = []
    for item in line_items_data:
        detail = f"{item['type_code']} — {item['description']}: {item['amount']}"
        if item["coverage_label"]:
            detail += f" ({item['coverage_label']})"
        details.append(detail)
    message = "\n".join([
        f"Hello {client_name},", "",
        f"{bookkeeper_name} added a financial entry to your {period_label} records.", "",
        *summary_lines, "", "New entry details", f"Entry date: {entry_date_formatted}",
        f"Transactions recorded: {line_item_count}",
        *(details or ["No individual transactions recorded."]), "",
        "Please contact your bookkeeper if you need to review the details.", "", "SafeBooks",
    ])

    logo_url = getattr(settings, "SAFEBOOKS_EMAIL_LOGO_URL", DEFAULT_EMAIL_LOGO_URL)

    # Rich HTML presentation context matching the SafeBooks design system
    html_context = {
        "client_name": client_name,
        "bookkeeper_name": bookkeeper_name,
        "bookkeeper_email": bookkeeper_email,
        "period_label": period_label,
        "entry_date_formatted": entry_date_formatted,
        **summary,
        "line_items": line_items_data,
        "line_item_count": line_item_count,
        "recipient_email": recipient_email,
        "logo_url": logo_url,
    }

    try:
        html_message = render_to_string(
            "emails/client_financial_record_notification.html",
            html_context,
        )
    except Exception as error:
        logger.warning(
            "Client notification template failed (%s); using plain text.", type(error).__name__,
        )
        html_message = None

    try:
        sent_count = send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [recipient_email],
            html_message=html_message,
            fail_silently=False,
        )
    except Exception as error:
        logger.warning(
            "Client notification failed (%s).", type(error).__name__,
        )
        return {
            "sent": False,
            "skipped": False,
            "reason": "Email delivery failed.",
        }

    if not email_count_confirmed(sent_count):
        return {"sent": False, "skipped": False, "reason": "The email backend did not accept the email."}

    return {
        "sent": True,
        "skipped": False,
        "reason": "",
    }
