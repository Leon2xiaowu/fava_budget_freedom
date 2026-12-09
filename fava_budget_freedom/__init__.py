from decimal import Decimal
from datetime import timedelta
from beancount.core.amount import Amount
from beancount.core.inventory import Inventory
from fava.ext import FavaExtensionBase
from fava.context import g

from .utils import get_report_date_range, calculate_year_progress, clean_pattern_for_link, is_subset
from .budget import BudgetParser
from .usage import UsageCalculator
from .calculator import BudgetCalculator

print("Loading fava_budget_freedom module...")

class BudgetFreedom(FavaExtensionBase):
    """
    Fava extension for advanced budget reporting.
    """
    report_title = "Budget Freedom"

    def __init__(self, ledger, config=None):
        print("BudgetFreedom extension initialized!")
        super().__init__(ledger, config)

    def generate_budget_report(self):
        """
        Parse budget directives and report account and tag usage.
        """
        entries, date_range = self._get_context()
        report_start, report_end = get_report_date_range(date_range)
        time_percent = calculate_year_progress(date_range)
        
        expense_account = self.ledger.options["name_expenses"]
        budget_parser = BudgetParser(self.ledger.all_entries)
        usage_calculator_all = UsageCalculator(self.ledger.all_entries, expense_account)
        budget_calculator = BudgetCalculator(usage_calculator_all)
        usage_calculator_report = UsageCalculator(entries, expense_account)

        budgets = budget_parser.parse_budget_definitions(report_end + timedelta(days=1))
        
        report_data = self._generate_report_rows(
            budgets, entries, report_start, report_end, time_percent,
            usage_calculator_report, budget_calculator
        )
        
        total_budget_row = None
        final_report_data = []
        tag_budget_rows = []
        
        for row in report_data:
            if row['pattern'].startswith("#"):
                tag_budget_rows.append(row)
            elif row['pattern'] == "Expenses:*":
                total_budget_row = row
            else:
                final_report_data.append(row)
        
        # If no Expenses:* pattern exists, summarize the configured account budgets.
        if total_budget_row is None and final_report_data:
            # Determine currency from first row
            first_row = final_report_data[0]
            currency = first_row['budget'].currency
            
            total_unadjusted_budget = Decimal(0)
            total_actual_amount = Decimal(0)
            
            for row in final_report_data:
                if row['budget'].currency == currency:
                    total_unadjusted_budget += row['unadjusted_budget'].number
                    total_actual_amount += row['total_actual'].number if row['total_actual'].number is not None else Decimal(0)
            
            unadjusted_percent = 0
            if total_unadjusted_budget != 0:
                unadjusted_percent = (total_actual_amount / total_unadjusted_budget) * 100
            
            total_budget_row = {
                'pattern': 'Total',
                'account_name': 'Expenses',
                'unadjusted_budget': Amount(total_unadjusted_budget, currency),
                'total_actual': Amount(total_actual_amount, currency),
                'unadjusted_percent': unadjusted_percent,
                'time_percent': time_percent
            }
            
        return {
            'report_data': final_report_data,
            'tag_budget_rows': tag_budget_rows,
            'range_start': report_start,
            'range_end': report_end,
            'total_budget_row': total_budget_row
        }

    def _generate_report_rows(self, budgets, entries, report_start, report_end, time_percent, usage_calculator, budget_calculator):
        # Filter budgets to only include those active during the report period
        filtered_budgets = {}
        for pattern, budget_list in budgets.items():
            # Get the latest budget for this pattern
            latest_budget = budget_list[-1]
            
            # Check if the budget is active during the report period
            # For monthly budgets: must be defined in the same year as report_start
            # For yearly budgets: must be defined in the same year as report_start
            # For other periods: more lenient (can span across years)
            if latest_budget['period'] in ['monthly', 'yearly']:
                if latest_budget['date'].year != report_start.year:
                    continue  # Skip this budget as it's not active for this year
            
            filtered_budgets[pattern] = budget_list
        
        # Attribute each posting to the most specific account budget and all matching tag budgets.
        usage_map = usage_calculator.calculate_all_usages(entries, filtered_budgets, report_start, report_end)
        
        # Calculate amortization details for sub-items
        amortization_details = usage_calculator.calculate_amortization_details(entries, filtered_budgets, report_start, report_end)
        
        # First pass: Calculate initial effective budgets for all patterns
        effective_budgets = {}
        rollovers = {}
        latest_budgets = {}
        
        for pattern, budget_list in filtered_budgets.items():
            latest_budgets[pattern] = budget_list[-1]
            eff_budget, rollover = budget_calculator.calculate_effective_budget(
                budget_list, report_start, report_end
            )
            effective_budgets[pattern] = eff_budget
            rollovers[pattern] = rollover

        # Subtract direct children within the account budget hierarchy.
        account_budgets = {
            pattern: budget for pattern, budget in effective_budgets.items()
            if not pattern.startswith("#")
        }
        adjusted_budgets = effective_budgets.copy()
        for parent_pattern, parent_budget in account_budgets.items():
            subtracted_amount = Decimal(0)
            
            # Find all subsets
            candidates = []
            for child_pattern, child_budget in account_budgets.items():
                if parent_pattern == child_pattern:
                    continue
                if child_budget.currency != parent_budget.currency:
                    continue
                
                if is_subset(child_pattern, parent_pattern):
                    candidates.append(child_pattern)
            
            # Filter for direct children only
            direct_children = []
            for c in candidates:
                is_nested = False
                for other in candidates:
                    if c == other: continue
                    if is_subset(c, other):
                        is_nested = True
                        break
                if not is_nested:
                    direct_children.append(c)
            
            for child_pattern in direct_children:
                subtracted_amount += effective_budgets[child_pattern].number
            
            new_amount = parent_budget.number - subtracted_amount
            adjusted_budgets[parent_pattern] = Amount(new_amount, parent_budget.currency)

        report_data = []
        for pattern in filtered_budgets:
            is_tag_budget = pattern.startswith("#")
            latest_budget = latest_budgets[pattern]
            effective_budget = adjusted_budgets[pattern]
            gross_budget = effective_budgets[pattern]
            rollover = rollovers[pattern]

            # Get actual usage from the pre-calculated map
            inventory = usage_map.get(pattern, Inventory())
            actual_amount = inventory.get_currency_units(effective_budget.currency)
            
            percent = 0
            actual_val = actual_amount.number if actual_amount.number is not None else Decimal(0)
            if effective_budget.number != 0:
                percent = (actual_val / effective_budget.number) * 100
            
            total_actual = actual_amount
            if not is_tag_budget:
                # Gross account usage includes the postings assigned to child budgets.
                total_actual = usage_calculator.calculate_usage_for_period(
                    report_start, report_end + timedelta(days=1), pattern, gross_budget.currency
                )
            total_actual_val = total_actual.number if total_actual.number is not None else Decimal(0)

            gross_percent = 0
            if gross_budget.number != 0:
                gross_percent = (total_actual_val / gross_budget.number) * 100
            
            account_name = None if is_tag_budget else clean_pattern_for_link(pattern)
            
            # Get amortization sub-items for this pattern
            amortization_items = []
            if pattern in amortization_details:
                for amort_account, inventory in amortization_details[pattern].items():
                    amort_amount = inventory.get_currency_units(effective_budget.currency)
                    if amort_amount.number and amort_amount.number > 0:
                        amortization_items.append({
                            'account': amort_account,
                            'amount': amort_amount
                        })

            report_data.append({
                'pattern': pattern,
                'account_name': account_name,
                'budget': effective_budget,
                'unadjusted_budget': gross_budget,
                'actual': actual_amount,
                'total_actual': total_actual,
                'percent': percent,
                'unadjusted_percent': gross_percent,
                'time_percent': time_percent,
                'period': latest_budget['period'],
                'rollover': rollover,
                'is_rollover': latest_budget['rollover'],
                'amortization_items': amortization_items
            })
        return report_data

    def _get_context(self):
        try:
            return g.filtered.entries, g.filtered.date_range
        except:
            return self.ledger.all_entries, None
