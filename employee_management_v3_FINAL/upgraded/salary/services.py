"""
Salary Management Services — v3.0
Pure calculation functions — no DB access, fully unit-testable.
"""

from typing import Dict, List, Optional
from .models import (get_effective_components, calculate_earnings,
                     calculate_deductions, get_employee_monthly_work_hours)


def calculate_net_salary(components: List[Dict],
                         as_of_date: Optional[str] = None) -> float:
    effective = get_effective_components(components, as_of_date)
    return calculate_earnings(effective) - calculate_deductions(effective)


def calculate_hourly_rate(net_salary: float, monthly_work_hours: int = 160) -> float:
    return net_salary / monthly_work_hours if monthly_work_hours > 0 else 0.0


def calculate_value_per_rupee(performance_score: Optional[float],
                              hourly_rate: float) -> Optional[float]:
    if performance_score is None or hourly_rate <= 0:
        return None
    return (performance_score / 100.0) / hourly_rate


def get_employee_performance_score(employee_id: int, conn) -> Optional[float]:
    """
    Fetch the latest performance rating for *employee_id* and convert to 0–100.
    *conn* is a live mysql.connector connection (dictionary cursor).
    """
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT rating FROM performance_reviews
            WHERE  employee_id = %s
            ORDER  BY created_at DESC
            LIMIT  1
        """, (employee_id,))
        row = cur.fetchone()
        cur.close()
        return (row['rating'] / 5.0) * 100 if row else None
    except Exception:
        return None


def validate_salary_component(data: Dict) -> List[str]:
    errors = []
    for f in ('component_type', 'label', 'amount', 'effective_from'):
        if not data.get(f):
            errors.append(f"{f} is required")

    valid_types = {'base', 'allowance', 'bonus', 'deduction'}
    if data.get('component_type') not in valid_types:
        errors.append(f"component_type must be one of {sorted(valid_types)}")

    try:
        if float(data.get('amount', 0)) <= 0:
            errors.append("amount must be greater than 0")
    except (ValueError, TypeError):
        errors.append("amount must be a valid number")

    try:
        from datetime import datetime
        eff_from = datetime.fromisoformat(data.get('effective_from', ''))
        if data.get('effective_to'):
            eff_to = datetime.fromisoformat(data['effective_to'])
            if eff_to < eff_from:
                errors.append("effective_to must be after effective_from")
    except ValueError:
        errors.append("Invalid date format — use YYYY-MM-DD")

    return errors


def validate_salary_request(data: Dict) -> List[str]:
    errors = []
    for f in ('request_type', 'requested_amount', 'reason'):
        if not data.get(f):
            errors.append(f"{f} is required")

    if data.get('request_type') not in ('hike', 'bonus'):
        errors.append("request_type must be 'hike' or 'bonus'")

    try:
        if float(data.get('requested_amount', 0)) <= 0:
            errors.append("requested_amount must be greater than 0")
    except (ValueError, TypeError):
        errors.append("requested_amount must be a valid number")


    return errors


def format_currency(amount: float) -> str:
    return f"₹{amount:,.2f}"


def get_salary_summary(employee_id: int, conn) -> Dict:
    """
    Return a comprehensive salary summary dict.
    *conn* is a live mysql.connector connection.
    """
    try:
        cur = conn.cursor(dictionary=True)

        cur.execute(
            "SELECT id, name, email, department, monthly_work_hours FROM employees WHERE id = %s",
            (employee_id,)
        )
        employee = cur.fetchone()
        if not employee:
            cur.close()
            return {'error': 'Employee not found'}

        cur.execute(
            "SELECT * FROM salary_components WHERE employee_id = %s",
            (employee_id,)
        )
        components = cur.fetchall()
        cur.close()

        net_salary   = calculate_net_salary(components)
        work_hours   = get_employee_monthly_work_hours(employee)
        hourly_rate  = calculate_hourly_rate(net_salary, work_hours)
        perf_score   = get_employee_performance_score(employee_id, conn)
        vpr          = calculate_value_per_rupee(perf_score, hourly_rate)

        eff = get_effective_components(components)
        return {
            'employee':          employee,
            'components':        eff,
            'net_salary':        net_salary or 0,
            'earnings':          calculate_earnings(eff) or 0,
            'deductions':        calculate_deductions(eff) or 0,
            'hourly_rate':       hourly_rate or 0,
            'performance_score': perf_score or 0,
            'value_per_rupee':   vpr or 0,
            'monthly_work_hours': work_hours,
        }
    except Exception as exc:
        return {'error': str(exc)}
