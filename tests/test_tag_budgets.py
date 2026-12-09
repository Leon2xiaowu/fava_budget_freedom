from datetime import date
from decimal import Decimal
from textwrap import dedent
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from beancount import loader

from fava_budget_freedom import BudgetFreedom


class TagBudgetTest(TestCase):
    def report(self, source, start=date(2026, 1, 1), end=date(2027, 1, 1)):
        entries, errors, options = loader.load_string(dedent(source))
        self.assertEqual(errors, [])
        extension = BudgetFreedom(SimpleNamespace(all_entries=entries, options=options))
        filtered = [entry for entry in entries if start <= entry.date < end]
        date_range = SimpleNamespace(begin=start, end=end)
        with patch.object(extension, "_get_context", return_value=(filtered, date_range)):
            return extension.generate_budget_report()

    def test_tags_overlap_without_changing_account_totals(self):
        report = self.report("""
            2026-01-01 open Expenses:Food
            2026-01-01 open Expenses:Travel
            2026-01-01 open Assets:Cash
            2026-01-01 open Assets:Savings
            2026-01-01 custom "budget" "Expenses:*" "yearly" 500 USD
            2026-01-01 custom "budget" "Expenses:Food" "yearly" 100 USD
            2026-01-01 custom "budget" "#trip" "yearly" 200 USD
            2026-01-01 custom "budget" "#work" "yearly" 100 USD

            2026-01-02 * "Meals and lodging" #trip #work
              Expenses:Food      30 USD
              Expenses:Travel    100 USD
              Assets:Cash       -130 USD
              Expenses:Food      40 EUR
              Assets:Cash        -40 EUR
              Assets:Savings     50 USD
              Assets:Cash        -50 USD

            2026-01-03 * "Refund" #trip
              Expenses:Food     -10 USD
              Assets:Cash        10 USD

            2026-01-04 * "Different tag" #trips
              Expenses:Food      20 USD
              Assets:Cash       -20 USD
        """)
        rows = {row["pattern"]: row for row in report["tag_budget_rows"]}
        self.assertEqual(rows["#trip"]["actual"].number, Decimal(120))
        self.assertEqual(rows["#trip"]["percent"], Decimal(60))
        self.assertEqual(rows["#work"]["actual"].number, Decimal(130))
        self.assertEqual(report["report_data"][0]["actual"].number, Decimal(40))
        self.assertEqual(report["total_budget_row"]["unadjusted_budget"].number, Decimal(500))
        self.assertEqual(report["total_budget_row"]["total_actual"].number, Decimal(140))

    def test_tag_rollover_uses_full_ledger_and_counts_amortization_once(self):
        report = self.report("""
            2026-01-01 open Expenses:Travel
            2026-01-01 open Equity:Amortization:Travel
            2026-01-01 open Assets:Cash
            2026-01-01 custom "budget" "#trip" "monthly" 100 USD "rollover"

            2026-01-31 * "January spending" #trip
              Expenses:Travel    30 USD
              Assets:Cash       -30 USD

            2026-02-28 * "Annual pass" #trip
              Equity:Amortization:Travel    40 USD
              Assets:Cash                   -40 USD

            2026-02-28 * "Generated amortization" #trip
              Equity:Amortization:Travel   -10 USD
              Expenses:Travel               10 USD

            2026-03-01 * "Outside report" #trip
              Expenses:Travel    40 USD
              Assets:Cash       -40 USD
        """, start=date(2026, 2, 1), end=date(2026, 3, 1))
        self.assertIsNone(report["total_budget_row"])
        self.assertEqual(report["report_data"], [])
        row, = report["tag_budget_rows"]
        self.assertEqual(row["rollover"], Decimal(70))
        self.assertEqual(row["budget"].number, Decimal(170))
        self.assertEqual(row["actual"].number, Decimal(40))
        item, = row["amortization_items"]
        self.assertEqual(item["account"], "Equity:Amortization:Travel")
        self.assertEqual(item["amount"].number, Decimal(40))

    def test_tag_budget_defined_on_report_end_with_custom_expense_root(self):
        report = self.report("""
            option "name_expenses" "Spending"
            2026-01-01 open Spending:Travel
            2026-01-01 open Assets:Cash
            2026-01-31 custom "budget" "#trip" "yearly" 100 USD
            2026-02-01 custom "budget" "#trip" "yearly" 200 USD

            2026-01-31 * "Travel" #trip
              Spending:Travel    25 USD
              Assets:Cash       -25 USD
        """, start=date(2026, 1, 1), end=date(2026, 2, 1))
        row, = report["tag_budget_rows"]
        self.assertEqual(row["budget"].number, Decimal(100))
        self.assertEqual(row["actual"].number, Decimal(25))
