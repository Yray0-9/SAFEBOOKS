"""Read-only worksheet comparisons over the already bounded report rows."""
from .recorded_profit_loss_service import compare_recorded_sales_and_expenses


def build_worksheet_net_sales(rows):
    """Preserve the worksheet's existing single-category and coverage behavior."""
    return compare_recorded_sales_and_expenses(rows, require_both_categories=False)
