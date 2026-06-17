"""
Salary Management Data Models — v3.0
Adapted for MySQL integer primary keys; no MongoDB / bson dependencies.
"""

from datetime import datetime, date
from typing import Dict, List, Optional, Any


class SalaryComponent:
    """Represents one salary component row (base, allowance, bonus, deduction)."""

    VALID_TYPES = {'base', 'allowance', 'bonus', 'deduction'}

    def __init__(self, employee_id: int, component_type: str, label: str,
                 amount: float, effective_from: str,
                 effective_to: Optional[str] = None,
                 created_by: Optional[int] = None):
        if component_type not in self.VALID_TYPES:
            raise ValueError(f"component_type must be one of {self.VALID_TYPES}")
        self.employee_id     = employee_id
        self.component_type  = component_type
        self.label           = label
        self.amount          = float(amount)
        self.effective_from  = effective_from
        self.effective_to    = effective_to
        self.created_by      = created_by
        self.created_at      = datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        return {
            'employee_id':    self.employee_id,
            'component_type': self.component_type,
            'label':          self.label,
            'amount':         self.amount,
            'effective_from': self.effective_from,
            'effective_to':   self.effective_to,
            'created_by':     self.created_by,
            'created_at':     self.created_at,
        }


class SalaryHistory:
    """Snapshot of an employee's salary for a period."""

    def __init__(self, employee_id: int, components_snapshot: List[Dict],
                 net_amount: float, period_start: str, period_end: str):
        self.employee_id          = employee_id
        self.components_snapshot  = components_snapshot
        self.net_amount           = float(net_amount)
        self.period_start         = period_start
        self.period_end           = period_end
        self.generated_at         = datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        import json
        return {
            'employee_id':         self.employee_id,
            'components_snapshot': json.dumps(self.components_snapshot),
            'net_amount':          self.net_amount,
            'period_start':        self.period_start,
            'period_end':          self.period_end,
            'generated_at':        self.generated_at,
        }


class SalaryRequest:
    """A hike / bonus request submitted by an employee."""

    VALID_TYPES = {'hike', 'bonus'}

    def __init__(self, employee_id: int, request_type: str,
                 requested_amount: float, reason: str,
                 attachment_filename: Optional[str] = None):
        if request_type not in self.VALID_TYPES:
            raise ValueError(f"request_type must be one of {self.VALID_TYPES}")
        self.employee_id         = employee_id
        self.request_type        = request_type
        self.requested_amount    = float(requested_amount)
        self.reason              = reason
        self.attachment_filename = attachment_filename
        self.status              = 'pending'
        self.admin_response      = None
        self.created_at          = datetime.now()
        self.resolved_at         = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'employee_id':         self.employee_id,
            'request_type':        self.request_type,
            'requested_amount':    self.requested_amount,
            'reason':              self.reason,
            'attachment_filename': self.attachment_filename,
            'status':              self.status,
            'admin_response':      self.admin_response,
            'created_at':          self.created_at,
            'resolved_at':         self.resolved_at,
        }


# ---------------------------------------------------------------------------
# Pure helper functions (no DB access — testable in isolation)
# ---------------------------------------------------------------------------

def get_effective_components(components: List[Dict],
                             as_of_date: Optional[str] = None) -> List[Dict]:
    """Return only components effective on *as_of_date* (defaults to today)."""
    target = as_of_date or date.today().isoformat()
    result = []
    for c in components:
        eff_from = str(c.get('effective_from', ''))
        eff_to   = str(c['effective_to']) if c.get('effective_to') else None
        if eff_from <= target and (eff_to is None or eff_to >= target):
            result.append(c)
    return result


def calculate_earnings(components: List[Dict]) -> float:
    return sum(float(c['amount']) for c in components
               if c.get('component_type') in ('base', 'allowance', 'bonus'))


def calculate_deductions(components: List[Dict]) -> float:
    return sum(float(c['amount']) for c in components
               if c.get('component_type') == 'deduction')


def get_employee_monthly_work_hours(employee: Dict) -> int:
    return int(employee.get('monthly_work_hours', 160))
