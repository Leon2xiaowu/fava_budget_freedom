from datetime import timedelta

from beancount.core import data
from beancount.core.inventory import Inventory

from .utils import matches_pattern


class UsageCalculator:
    """Calculate account and tag budget usage from transactions."""

    def __init__(self, all_entries, expense_account="Expenses"):
        self.all_entries = all_entries
        self.expense_account = expense_account

    def _is_amortization_transaction(self, entry):
        """Identify generated amortization transactions by their equity offset."""
        return any(
            posting.account.startswith("Equity:Amortization:") and posting.units.number < 0
            for posting in entry.postings
        )

    def _transform_amortization_account(self, account, amount):
        """Treat the original amortized purchase as an expense."""
        if account.startswith("Equity:Amortization:") and amount > 0:
            return "Expenses:" + account[len("Equity:Amortization:"):]
        return account

    def _iter_budget_postings(self, entries, patterns, start_date, end_date):
        """Yield assignments for the half-open date range."""
        account_patterns = sorted(
            (pattern for pattern in patterns if not pattern.startswith("#")),
            key=len,
            reverse=True,
        )
        tag_patterns = [pattern for pattern in patterns if pattern.startswith("#")]
        if not account_patterns and not tag_patterns:
            return

        for entry in entries:
            if not isinstance(entry, data.Transaction) or not start_date <= entry.date < end_date:
                continue
            if self._is_amortization_transaction(entry):
                continue

            matching_tags = [
                pattern for pattern in tag_patterns if pattern[1:] in (entry.tags or ())
            ]
            for posting in entry.postings:
                account = self._transform_amortization_account(
                    posting.account, posting.units.number
                )
                for pattern in account_patterns:
                    if matches_pattern(account, pattern):
                        yield pattern, posting
                        break

                if account != posting.account or account.startswith(self.expense_account + ":"):
                    for pattern in matching_tags:
                        yield pattern, posting

    def calculate_usage_for_period(self, start_date, end_date, pattern, currency):
        """Calculate gross usage from all entries up to the exclusive end date."""
        inventory = Inventory()
        for _, posting in self._iter_budget_postings(
            self.all_entries, (pattern,), start_date, end_date
        ):
            inventory.add_amount(posting.units)
        return inventory.get_currency_units(currency)

    def calculate_all_usages(self, entries, budgets, start_date, end_date):
        """Calculate usage through the inclusive end date from the report entries."""
        usage = {pattern: Inventory() for pattern in budgets}
        for pattern, posting in self._iter_budget_postings(
            entries, budgets, start_date, end_date + timedelta(days=1)
        ):
            usage[pattern].add_amount(posting.units)
        return usage

    def calculate_amortization_details(self, entries, budgets, start_date, end_date):
        """Group original amortized purchases by budget and equity account."""
        details = {pattern: {} for pattern in budgets}
        for pattern, posting in self._iter_budget_postings(
            entries, budgets, start_date, end_date + timedelta(days=1)
        ):
            if posting.account.startswith("Equity:Amortization:") and posting.units.number > 0:
                accounts = details[pattern]
                if posting.account not in accounts:
                    accounts[posting.account] = Inventory()
                accounts[posting.account].add_amount(posting.units)
        return details
