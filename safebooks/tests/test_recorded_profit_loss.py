from copy import deepcopy
from unittest import TestCase

from safebooks.services.recorded_profit_loss_service import build_recorded_profit_loss
from safebooks.services.worksheet_report_service import build_worksheet_net_sales


def line(month, code, amount, coverage="monthly", year=2026, parent="monthly", **extra):
    return {
        "entry_date": f"{year}-{month:02d}-01",
        "type_code": code,
        "amount": str(amount),
        "coverage_frequency": coverage,
        "frequency": parent,
        **extra,
    }


class RecordedProfitLossTests(TestCase):
    def test_sales_less_expenses_ignores_tax_custom_and_supporting_amounts(self):
        rows = [
            line(3, "Sales", "100000"),
            line(3, "Expenses", "70000", description="Includes recorded tax expense"),
            line(3, "2551Q", "5000", "quarterly", cogs_cos="30000", tax_withheld="2000"),
            line(3, "2307", "1000", income_payments_2307="9000"),
            line(3, "Custom payment", "10", description="Expenses"),
        ]
        before = deepcopy(rows)
        result = build_recorded_profit_loss(rows)
        self.assertEqual(result["total"], "30000.00")
        self.assertEqual(result["status"], "calculated")
        self.assertEqual(result["outcome"], "profit")
        self.assertEqual(result["sales_basis"], "100000.00")
        self.assertEqual(result["expenses_basis"], "70000.00")
        self.assertEqual(result["periods"]["2026-03"]["coverage_label"], "Mar 2026")
        self.assertEqual(rows, before)

    def test_losses_break_even_and_recorded_zero_are_valid_results(self):
        cases = [
            ("50.01", "75.02", "-25.01", "loss"),
            ("100", "100", "0.00", "break_even"),
            ("0", "0", "0.00", "break_even"),
            ("100", "0", "100.00", "profit"),
            ("0", "25", "-25.00", "loss"),
        ]
        for sales, expenses, expected, outcome in cases:
            with self.subTest(sales=sales, expenses=expenses):
                result = build_recorded_profit_loss([line(1, "Sales", sales), line(1, "Expenses", expenses)])
                self.assertEqual(result["status"], "calculated")
                self.assertEqual(result["total"], expected)
                self.assertEqual(result["outcome"], outcome)
                self.assertEqual(result["periods"]["2026-01"]["outcome"], outcome)

    def test_missing_category_is_unknown_without_altering_worksheet_results(self):
        for code, missing, legacy_total in [("Sales", "expenses", "100.00"), ("Expenses", "sales", "-100.00")]:
            with self.subTest(code=code):
                rows = [line(1, code, "100"), line(1, "Tax", "50")]
                result = build_recorded_profit_loss(rows)
                period = result["periods"]["2026-01"]
                self.assertIsNone(period[f"{missing}_basis"])
                self.assertEqual(period["reason"], f"{missing.capitalize()} not recorded")
                self.assertEqual(result["status"], "incomplete")
                self.assertIsNone(result["total"])
                self.assertIsNone(period["outcome"])
                self.assertEqual(build_worksheet_net_sales(rows)["total"], legacy_total)

    def test_empty_or_tax_only_records_have_no_profit_loss(self):
        for rows in ([], [line(3, "2551Q", "500", "quarterly"), line(3, "Other", "10")]):
            self.assertEqual(build_recorded_profit_loss(rows), {
                "periods": {}, "total": None, "status": "no_sales_or_expenses",
                "outcome": None, "sales_basis": None, "expenses_basis": None,
            })

    def test_separate_monthly_entries_are_combined_with_exact_cents(self):
        result = build_recorded_profit_loss([
            line(1, " SALES ", "100.01"), line(1, "sales", "0.02", entry_date="2026-01-15"),
            line(1, "Expenses", "50.01", entry_date="2026-01-31"),
            line(2, "Sales", "20"), line(2, "Expenses", "30"),
        ])
        self.assertEqual(result["periods"]["2026-01"]["amount"], "50.02")
        self.assertEqual(result["periods"]["2026-02"]["amount"], "-10.00")
        self.assertEqual(result["total"], "40.02")
        self.assertEqual(result["sales_basis"], "120.03")
        self.assertEqual(result["expenses_basis"], "80.01")

    def test_mixed_coverage_compares_the_whole_quarter_once(self):
        rows = [line(1, "Sales", "122000"), line(2, "Sales", "128000"),
                line(3, "Sales", "137500"), line(3, "Expenses", "290500", "quarterly"),
                line(3, "Sales", "1000", "quarterly"), line(1, "Expenses", "500")]
        result = build_recorded_profit_loss(rows)
        quarter = result["periods"]["2026-03"]
        self.assertEqual(quarter["coverage_label"], "Jan–Mar 2026")
        self.assertEqual(quarter["amount"], "97500.00")
        self.assertEqual(quarter["outcome"], "profit")
        self.assertEqual(result["sales_basis"], "388500.00")
        self.assertEqual(result["expenses_basis"], "291000.00")
        self.assertEqual(result["total"], build_worksheet_net_sales(rows)["total"])
        for month in ("2026-01", "2026-02"):
            self.assertEqual(result["periods"][month]["status"], "covered")
            self.assertIsNone(result["periods"][month]["amount"])
            self.assertIsNone(result["periods"][month]["outcome"])

    def test_partial_quarter_and_partial_overall_result_are_withheld(self):
        rows = [line(1, "Sales", "100"), line(3, "Sales", "150"),
                line(3, "Expenses", "100", "quarterly"), line(4, "Sales", "80"),
                line(4, "Expenses", "40")]
        result = build_recorded_profit_loss(rows)
        self.assertEqual(result["periods"]["2026-03"]["reason"], "Incomplete Sales coverage")
        self.assertIsNone(result["periods"]["2026-03"]["amount"])
        self.assertEqual(result["periods"]["2026-04"]["amount"], "40.00")
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["total"])
        self.assertIsNone(result["outcome"])
        rows.append(line(2, "Sales", "0"))
        self.assertEqual(build_recorded_profit_loss(rows)["total"], "190.00")

    def test_legacy_cross_year_anchors_preserve_exact_coverage(self):
        rows = [line(2, "Sales", "75000", None, parent="quarterly"),
                line(2, "Expenses", "1000", None, parent="quarterly")]
        result = build_recorded_profit_loss(rows)
        self.assertEqual(result["total"], "74000.00")
        self.assertEqual(result["periods"]["2026-02"]["coverage_label"], "Dec 2025–Feb 2026")
        result = build_recorded_profit_loss(rows + [line(3, "Expenses", "1000", "quarterly")])
        self.assertEqual(result["periods"]["2026-03"]["reason"], "Different covered periods")
        self.assertIsNone(result["total"])

    def test_legacy_annual_and_unsupported_coverage(self):
        rows = [line(month, "Sales", "100") for month in range(1, 13)]
        rows.append(line(12, "Expenses", "200", None, parent="annually"))
        result = build_recorded_profit_loss(rows)
        self.assertEqual(result["total"], "1000.00")
        self.assertEqual(result["periods"]["2026-12"]["coverage_label"], "Jan–Dec 2026")
        invalid = build_recorded_profit_loss([line(12, "Sales", "100", "unsupported"), line(12, "Expenses", "20")])
        self.assertEqual(invalid["periods"]["2026-12"]["reason"], "Unsupported saved coverage")
        self.assertIsNone(invalid["total"])
