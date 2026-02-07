from datetime import date
from dateutil.relativedelta import relativedelta
from decimal import Decimal
from .usage import UsageCalculator


class ComparisonCalculator:
    """
    Calculates period-over-period comparisons (MoM and YoY) for budget tracking.
    Uses comparable time windows to ensure fair comparison when the current period is incomplete.
    """

    def __init__(self, ledger, all_entries):
        """
        Initialize the comparison calculator.

        Args:
            ledger: Beancount ledger instance.
            all_entries: All entries from the ledger (for historical data).
        """
        self.ledger = ledger
        self.usage_calculator = UsageCalculator(all_entries)

    def calculate_comparison(self, pattern, currency, period, report_start, report_end):
        """
        Calculate MoM (Month-over-Month / Previous Period) and YoY (Year-over-Year) comparisons.

        Args:
            pattern: Account pattern to match.
            currency: Currency to calculate.
            period: Budget period type ('monthly', 'yearly', 'weekly', 'quarterly').
            report_start: Current report period start date.
            report_end: Current report period end date.

        Returns:
            Dictionary with keys:
                - prev_actual: Amount object for previous period (or None)
                - yoy_actual: Amount object for year-over-year period (or None)
                - prev_change: Percentage change from previous period (or None)
                - yoy_change: Percentage change from year-over-year (or None)
                - is_new_budget: True if no historical data exists
        """
        current_date = date.today()
        
        # Only show MoM/YoY for current year data to avoid confusion
        # When viewing historical data, comparisons are not meaningful
        if report_end.year < current_date.year:
            return {
                'current_actual': None,
                'current_ytd': None,
                'prev_actual': None,
                'yoy_actual': None,
                'prev_change': None,
                'yoy_change': None,
                'is_new_budget': False
            }

        # Get comparable date ranges
        date_ranges = self._get_comparable_date_ranges(period, report_start, report_end, current_date)

        if date_ranges is None:
            # Period type not supported yet (weekly, quarterly)
            return {
                'current_actual': None,
                'current_ytd': None,
                'prev_actual': None,
                'yoy_actual': None,
                'prev_change': None,
                'yoy_change': None,
                'is_new_budget': False
            }

        # Unpack date ranges - now includes current period info for monthly/yearly
        if period in ['monthly', 'yearly']:
            prev_start, prev_end, yoy_start, yoy_end, current_start, current_end = date_ranges
        else:
            prev_start, prev_end, yoy_start, yoy_end = date_ranges
            # Fallback for unsupported periods
            elapsed_days = min(
                (current_date - report_start).days,
                (report_end - report_start).days
            )
            current_start = report_start
            current_end = report_start + relativedelta(days=elapsed_days + 1)

        # Calculate current period actual (for change percentage calculation)
        # Use the same time window as previous/yoy periods for fair comparison
        current_actual = self.usage_calculator.calculate_usage_for_period(
            current_start, current_end, pattern, currency
        )
        current_amount = current_actual.number if current_actual else Decimal(0)

        # Calculate previous period actual
        prev_actual = None
        if prev_start and prev_end:
            prev_actual = self.usage_calculator.calculate_usage_for_period(
                prev_start, prev_end, pattern, currency
            )

        # Calculate year-over-year actual
        yoy_actual = None
        current_ytd = None
        if yoy_start and yoy_end:
            yoy_actual = self.usage_calculator.calculate_usage_for_period(
                yoy_start, yoy_end, pattern, currency
            )
            
            # For YoY comparison, calculate year-to-date current amount
            # This provides a more meaningful year-over-year comparison
            ytd_start = date(current_date.year, 1, 1)
            ytd_end = current_date + relativedelta(days=1)  # exclusive end
            current_ytd = self.usage_calculator.calculate_usage_for_period(
                ytd_start, ytd_end, pattern, currency
            )
            current_ytd_amount = current_ytd.number if current_ytd else Decimal(0)
            yoy_change = self._calculate_change_percent(current_ytd_amount, yoy_actual)
        else:
            yoy_change = None

        # Determine if this is a new budget (no historical data)
        # Only mark as new budget if there's no data at all in the previous period
        is_new_budget = (prev_actual is None)

        # Calculate MoM percentage change (uses current period amount)
        prev_change = self._calculate_change_percent(current_amount, prev_actual)

        return {
            'current_actual': current_actual,
            'current_ytd': current_ytd,
            'prev_actual': prev_actual,
            'yoy_actual': yoy_actual,
            'prev_change': prev_change,
            'yoy_change': yoy_change,
            'is_new_budget': is_new_budget
        }

    def _get_comparable_date_ranges(self, period, report_start, report_end, current_date):
        """
        Calculate comparable date ranges for previous period and year-over-year.
        Uses the same elapsed days to ensure fair comparison when current period is incomplete.

        Args:
            period: Budget period type.
            report_start: Current report period start date.
            report_end: Current report period end date.
            current_date: Today's date.

        Returns:
            Tuple of (prev_start, prev_end, yoy_start, yoy_end) or None if period not supported.
            For yearly budgets, yoy_start and yoy_end will be None.
        """
        if period == 'monthly':
            # For monthly budgets, calculate based on the current month, not the full report range
            # Use the first day of current_date's month as the period start
            period_start = date(current_date.year, current_date.month, 1)
            # Calculate elapsed days within the current month
            elapsed_days = (current_date - period_start).days
            
            # Previous month (MoM)
            prev_start = period_start - relativedelta(months=1)
            prev_month_end = period_start - relativedelta(days=1)  # Last day of previous month
            # Use same elapsed days, but don't exceed previous month's length
            actual_prev_days = min(elapsed_days, (prev_month_end - prev_start).days + 1)
            prev_end = prev_start + relativedelta(days=actual_prev_days)  # exclusive end

            # Year-over-year (year-to-date comparison with last year)
            # Compare 2026 Jan 1 - Feb 7 with 2025 Jan 1 - Feb 7
            yoy_start = date(current_date.year - 1, 1, 1)  # Last year's Jan 1
            yoy_end = date(current_date.year - 1, current_date.month, current_date.day) + relativedelta(days=1)  # Same day last year + 1 (exclusive)

            return (prev_start, prev_end, yoy_start, yoy_end, period_start, period_start + relativedelta(days=elapsed_days))

        elif period == 'yearly':
            # For yearly budgets:
            # MoM compares with same progress in previous year
            # YoY is not applicable (N/A) since yearly budget itself is year-based
            # Calculate elapsed days in current period (don't exceed period end)
            elapsed_days = min(
                (current_date - report_start).days,
                (report_end - report_start).days
            )
            
            prev_start = report_start - relativedelta(years=1)
            prev_period_end = report_end - relativedelta(years=1)
            actual_prev_days = min(elapsed_days, (prev_period_end - prev_start).days)
            prev_end = prev_start + relativedelta(days=actual_prev_days + 1)

            current_end = report_start + relativedelta(days=elapsed_days + 1)
            return (prev_start, prev_end, None, None, report_start, current_end)

        elif period == 'weekly':
            # TODO: Implement weekly comparison
            return None

        elif period == 'quarterly':
            # TODO: Implement quarterly comparison
            return None

        else:
            return None

    @staticmethod
    def _calculate_change_percent(current_amount, previous_amount_obj):
        """
        Calculate percentage change from previous to current.

        Args:
            current_amount: Current period amount (Decimal).
            previous_amount_obj: Previous period Amount object (or None).

        Returns:
            Percentage change as float, or None if calculation not possible.
        """
        if previous_amount_obj is None:
            return None

        previous_amount = previous_amount_obj.number
        if previous_amount == 0:
            return None

        change = ((current_amount - previous_amount) / previous_amount) * 100
        return float(change)
