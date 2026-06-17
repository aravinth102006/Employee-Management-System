"""
Salary Management Routes — v3.0
Flask blueprint, fully ported to MySQL.
All MongoDB / bson / MockDB references removed.
Uses the app's connection pool via flask.current_app.get_db().
"""

import csv
import io
import os
import json
from datetime import datetime, date
from functools import wraps

from flask import (Blueprint, render_template, request, jsonify,
                   redirect, url_for, session, flash,
                   send_from_directory, current_app)
from werkzeug.utils import secure_filename

from .models import (SalaryComponent, SalaryHistory, SalaryRequest,
                     get_effective_components)
from .services import (calculate_net_salary, calculate_hourly_rate,
                       calculate_value_per_rupee, get_employee_performance_score,
                       validate_salary_component, validate_salary_request,
                       format_currency, get_salary_summary)

salary_bp = Blueprint('salary', __name__)

# ---------------------------------------------------------------------------
# Module initialisation (called from app factory)
# ---------------------------------------------------------------------------

_app = None  # holds a reference to the Flask app after init


def init_salary_module(app):
    global _app
    _app = app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _db():
    """Return a live MySQL connection from the pool."""
    return current_app.get_db()


SALARY_UPLOAD_FOLDER = 'static/uploads/salary_requests'
os.makedirs(SALARY_UPLOAD_FOLDER, exist_ok=True)
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf'}


def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[-1].lower() in ALLOWED_EXTENSIONS


# ---------------------------------------------------------------------------
# Auth decorators (local, return JSON errors for API routes)
# ---------------------------------------------------------------------------

def admin_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        if session.get('user_role') != 'admin':
            return jsonify({'error': 'Admin privileges required'}), 403
        return f(*args, **kwargs)
    return wrapped


def employee_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return wrapped


def _log(action, target, details=None):
    """Thin wrapper that delegates to the main app's audit logger."""
    try:
        current_app.log_audit_event(action, target, session.get('user_id'), details)
    except Exception as exc:
        print(f"[salary audit] {exc}")


# ---------------------------------------------------------------------------
# Admin — dashboard
# ---------------------------------------------------------------------------

@salary_bp.route('/admin')
@admin_required
def admin_dashboard():
    conn = _db()
    cur  = conn.cursor(dictionary=True)

    cur.execute("SELECT id, name, email, department, photo FROM employees")
    emp_list = cur.fetchall()

    employee_summaries = []
    for emp in emp_list:
        summary = get_salary_summary(emp['id'], conn)
        if 'error' not in summary:
            employee_summaries.append({
                'employee':         emp,
                'net_salary':       summary['net_salary'],
                'hourly_rate':      summary['hourly_rate'],
                'performance_score': summary['performance_score'],
                'value_per_rupee':  summary['value_per_rupee'],
            })

    cur.execute("""
        SELECT sr.*, e.name AS employee_name, e.email AS employee_email
        FROM   salary_requests sr
        JOIN   employees e ON e.id = sr.employee_id
        WHERE  sr.status = 'pending'
        ORDER  BY sr.created_at DESC
    """)
    pending_requests = cur.fetchall()
    cur.close()

    _log('VIEW_SALARY_ADMIN', 'salary_admin_dashboard')
    return render_template('salary/salary_admin.html',
                           employee_summaries=employee_summaries,
                           pending_requests=pending_requests)


# ---------------------------------------------------------------------------
# Admin — salary components
# ---------------------------------------------------------------------------

@salary_bp.route('/admin/<int:employee_id>/components')
@admin_required
def get_employee_components(employee_id):
    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT * FROM salary_components WHERE employee_id = %s ORDER BY created_at DESC",
        (employee_id,)
    )
    components = cur.fetchall()
    cur.close()
    # Serialise dates
    for c in components:
        for k, v in c.items():
            if isinstance(v, (datetime, date)):
                c[k] = v.isoformat()
    return jsonify(components)


@salary_bp.route('/admin/<int:employee_id>/components', methods=['POST'])
@admin_required
def add_employee_component(employee_id):
    data = request.get_json() or {}
    data['employee_id'] = employee_id
    errors = validate_salary_component(data)
    if errors:
        return jsonify({'error': 'Validation failed', 'details': errors}), 400

    conn = _db()
    cur  = conn.cursor()
    cur.execute("""
        INSERT INTO salary_components
            (employee_id, component_type, label, amount, effective_from, effective_to, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
    """, (employee_id, data['component_type'], data['label'],
          float(data['amount']), data['effective_from'],
          data.get('effective_to'), session['user_id']))
    conn.commit()
    new_id = cur.lastrowid
    cur.close()

    _log('ADD_SALARY_COMPONENT', f'employee_{employee_id}', {
        'component_type': data['component_type'],
        'label': data['label'],
        'amount': data['amount'],
    })
    return jsonify({'message': 'Component added', 'id': new_id})


@salary_bp.route('/admin/components/<int:component_id>', methods=['DELETE'])
@admin_required
def delete_component(component_id):
    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM salary_components WHERE id = %s", (component_id,))
    comp = cur.fetchone()
    if not comp:
        cur.close()
        return jsonify({'error': 'Component not found'}), 404

    cur.execute("DELETE FROM salary_components WHERE id = %s", (component_id,))
    conn.commit()
    cur.close()

    _log('DELETE_SALARY_COMPONENT', f'component_{component_id}', {
        'employee_id': comp['employee_id'],
        'component_type': comp['component_type'],
        'label': comp['label'],
    })
    return jsonify({'message': 'Component deleted'})


# ---------------------------------------------------------------------------
# Admin — salary history (snapshots)
# ---------------------------------------------------------------------------

@salary_bp.route('/admin/<int:employee_id>/generate', methods=['POST'])
@admin_required
def generate_salary_history(employee_id):
    data         = request.get_json() or {}
    period_start = data.get('period_start')
    period_end   = data.get('period_end')
    if not period_start or not period_end:
        return jsonify({'error': 'period_start and period_end are required'}), 400

    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT * FROM salary_components WHERE employee_id = %s",
        (employee_id,)
    )
    components = cur.fetchall()

    effective   = get_effective_components(components, period_end)
    net_amount  = calculate_net_salary(effective, period_end)

    cur.execute("""
        INSERT INTO salary_history
            (employee_id, components_snapshot, net_amount, period_start, period_end)
        VALUES (%s,%s,%s,%s,%s)
    """, (employee_id, json.dumps(effective, default=str),
          net_amount, period_start, period_end))
    conn.commit()
    new_id = cur.lastrowid
    cur.close()

    _log('GENERATE_SALARY_HISTORY', f'employee_{employee_id}', {
        'period_start': period_start,
        'period_end': period_end,
        'net_amount': net_amount,
    })
    return jsonify({'message': 'Salary history generated', 'id': new_id})


# ---------------------------------------------------------------------------
# Admin — approve / reject salary requests (MySQL transactions)
# ---------------------------------------------------------------------------

@salary_bp.route('/requests/<int:request_id>/approve', methods=['POST'])
@admin_required
def approve_salary_request(request_id):
    conn = _db()
    cur  = conn.cursor(dictionary=True)

    cur.execute("SELECT * FROM salary_requests WHERE id = %s", (request_id,))
    sal_req = cur.fetchone()
    if not sal_req:
        cur.close()
        return jsonify({'success': False, 'error': 'Request not found'}), 404
    if sal_req['status'] != 'pending':
        cur.close()
        return jsonify({'success': False, 'error': 'Request already processed'}), 400

    try:
        # Ensure no existing transaction is open
        try:
            conn.rollback()
        except Exception:
            pass

        # Begin transaction
        conn.start_transaction()

        # Mark approved
        cur.execute("""
            UPDATE salary_requests
            SET status='approved', resolved_at=%s
            WHERE id=%s
        """, (datetime.now(), request_id))

        emp_id = int(sal_req['employee_id'])

        if sal_req['request_type'] == 'hike':
            cur.execute("""
                SELECT amount FROM salary_components
                WHERE  employee_id = %s AND component_type = 'base'
                ORDER  BY created_at DESC LIMIT 1
            """, (emp_id,))
            row          = cur.fetchone()
            current_base = float(row['amount']) if row else 0.0
            new_base     = current_base + float(sal_req['requested_amount'])
            cur.execute("""
                INSERT INTO salary_components
                    (employee_id, component_type, label, amount, effective_from, created_by)
                VALUES (%s,'base','Base Salary (Updated)',%s,%s,%s)
            """, (emp_id, new_base, date.today().isoformat(), session['user_id']))

        elif sal_req['request_type'] == 'bonus':
            cur.execute("""
                INSERT INTO salary_components
                    (employee_id, component_type, label, amount, effective_from, created_by)
                VALUES (%s,'bonus','Approved Bonus',%s,%s,%s)
            """, (emp_id, float(sal_req['requested_amount']),
                  date.today().isoformat(), session['user_id']))

        conn.commit()

        # Gather response data
        summary         = get_salary_summary(emp_id, conn)
        pending_count   = _count_pending(conn)
        total_payroll   = _calc_total_payroll(conn)

        cur.close()
        _log('APPROVE_SALARY_REQUEST', f'request_{request_id}', {
            'employee_id': emp_id,
            'request_type': sal_req['request_type'],
            'requested_amount': float(sal_req['requested_amount']),
        })
        return jsonify({
            'success': True,
            'payroll_total':   float(total_payroll),
            'pending_count':   int(pending_count),
            'employee_update': {
                'employee_id':      int(emp_id),
                'net_salary':       float(summary.get('net_salary', 0)),
                'request_type':     str(sal_req['request_type']),
                'requested_amount': float(sal_req['requested_amount']),
            }
        })

    except Exception as exc:
        conn.rollback()
        cur.close()
        return jsonify({'success': False, 'error': str(exc)}), 500


@salary_bp.route('/requests/<int:request_id>/reject', methods=['POST'])
@admin_required
def reject_salary_request(request_id):
    conn = _db()
    cur  = conn.cursor(dictionary=True)

    cur.execute("SELECT * FROM salary_requests WHERE id = %s", (request_id,))
    sal_req = cur.fetchone()
    if not sal_req:
        cur.close()
        return jsonify({'success': False, 'error': 'Request not found'}), 404
    if sal_req['status'] != 'pending':
        cur.close()
        return jsonify({'success': False, 'error': 'Request already processed'}), 400

    try:
        # Ensure no existing transaction is open
        try:
            conn.rollback()
        except Exception:
            pass

        conn.start_transaction()
        cur.execute("""
            UPDATE salary_requests
            SET status='rejected', resolved_at=%s
            WHERE id=%s
        """, (datetime.now(), request_id))
        conn.commit()

        emp_id        = int(sal_req['employee_id'])
        pending_count = _count_pending(conn)
        total_payroll = _calc_total_payroll(conn)

        cur.close()
        _log('REJECT_SALARY_REQUEST', f'request_{request_id}', {
            'employee_id':      emp_id,
            'request_type':     sal_req['request_type'],
            'requested_amount': float(sal_req['requested_amount']),
        })
        return jsonify({
            'success':       True,
            'payroll_total': float(total_payroll),
            'pending_count': int(pending_count),
            'employee_update': {
                'employee_id':      int(emp_id),
                'request_type':     str(sal_req['request_type']),
                'requested_amount': float(sal_req['requested_amount']),
            }
        })

    except Exception as exc:
        conn.rollback()
        cur.close()
        return jsonify({'success': False, 'error': str(exc)}), 500


# ---------------------------------------------------------------------------
# Admin — exports & refresh
# ---------------------------------------------------------------------------

@salary_bp.route('/admin/export/history')
@admin_required
def export_salary_history():
    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM salary_history ORDER BY generated_at DESC")
    history = cur.fetchall()
    cur.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Employee ID', 'Period Start', 'Period End', 'Net Amount', 'Generated At'])
    for r in history:
        writer.writerow([r['employee_id'], r['period_start'], r['period_end'],
                         r['net_amount'], r['generated_at']])
    output.seek(0)
    return output.getvalue(), 200, {
        'Content-Type': 'text/csv',
        'Content-Disposition': 'attachment; filename=salary_history.csv',
    }


@salary_bp.route('/admin/export/payroll')
@admin_required
def export_payroll_snapshot():
    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute("SELECT id, name, email, department FROM employees")
    emp_list = cur.fetchall()
    cur.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Employee ID', 'Name', 'Email', 'Department',
                     'Net Salary', 'Hourly Rate', 'Performance Score'])
    for emp in emp_list:
        s = get_salary_summary(emp['id'], conn)
        if 'error' not in s:
            writer.writerow([emp['id'], emp['name'], emp['email'],
                             emp.get('department', ''),
                             s['net_salary'], s['hourly_rate'],
                             s['performance_score'] or 'N/A'])
    output.seek(0)
    return output.getvalue(), 200, {
        'Content-Type': 'text/csv',
        'Content-Disposition': 'attachment; filename=payroll_snapshot.csv',
    }


@salary_bp.route('/admin/refresh-data')
@admin_required
def refresh_salary_data():
    conn = _db()
    cur  = conn.cursor(dictionary=True)
    cur.execute("SELECT id, name, email, department FROM employees")
    emp_list = cur.fetchall()

    summaries = []
    for emp in emp_list:
        s = get_salary_summary(emp['id'], conn)
        if 'error' not in s:
            summaries.append({
                'employee':         emp,
                'net_salary':       s['net_salary'],
                'hourly_rate':      s['hourly_rate'],
                'performance_score': s['performance_score'],
                'value_per_rupee':  s['value_per_rupee'],
            })

    cur.execute("""
        SELECT sr.*, e.name AS employee_name, e.email AS employee_email
        FROM   salary_requests sr
        JOIN   employees e ON e.id = sr.employee_id
        WHERE  sr.status = 'pending'
        ORDER  BY sr.created_at DESC
    """)
    pending = cur.fetchall()
    cur.close()

    # Serialise datetimes
    for r in pending:
        for k, v in r.items():
            if isinstance(v, (datetime, date)):
                r[k] = v.isoformat()

    total_payroll = sum(s['net_salary'] for s in summaries)
    return jsonify({
        'employee_summaries': summaries,
        'pending_requests':   pending,
        'total_payroll':      total_payroll,
        'total_employees':    len(summaries),
        'pending_count':      len(pending),
    })


# ---------------------------------------------------------------------------
# Employee — salary page
# ---------------------------------------------------------------------------

@salary_bp.route('/employee')
@employee_required
def employee_salary():
    emp_id = session['user_id']
    conn   = _db()
    summary = get_salary_summary(emp_id, conn)
    if 'error' in summary:
        flash(f'Error loading salary data: {summary["error"]}', 'error')
        return redirect(url_for('dashboard'))

    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT * FROM salary_requests WHERE employee_id = %s ORDER BY created_at DESC",
        (emp_id,)
    )
    requests_list = cur.fetchall()
    cur.close()

    # Serialise dates
    for r in requests_list:
        for k, v in r.items():
            if isinstance(v, (datetime, date)):
                r[k] = v.isoformat()

    return render_template('salary/employee_salary.html',
                           summary=summary,
                           requests=requests_list)


@salary_bp.route('/employee/request', methods=['POST'])
@employee_required
def submit_salary_request():
    emp_id = session['user_id']
    data   = {
        'request_type':     request.form.get('request_type'),
        'requested_amount': request.form.get('requested_amount'),
        'reason':           request.form.get('reason'),
    }
    errors = validate_salary_request(data)
    if errors:
        return jsonify({'error': 'Validation failed', 'details': errors}), 400

    attachment_filename = None
    if 'attachment' in request.files:
        f = request.files['attachment']
        if f and f.filename:
            if not _allowed_file(f.filename):
                return jsonify({'error': 'Invalid file type'}), 400
            fname = secure_filename(
                f"{emp_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{f.filename}"
            )
            f.save(os.path.join(SALARY_UPLOAD_FOLDER, fname))
            attachment_filename = fname

    conn = _db()
    cur  = conn.cursor()
    cur.execute("""
        INSERT INTO salary_requests
            (employee_id, request_type, requested_amount, reason, attachment_filename)
        VALUES (%s,%s,%s,%s,%s)
    """, (emp_id, data['request_type'], float(data['requested_amount']),
          data['reason'], attachment_filename))
    conn.commit()
    new_id = cur.lastrowid
    cur.close()

    _log('SUBMIT_SALARY_REQUEST', f'request_{new_id}', {
        'request_type': data['request_type'],
        'requested_amount': data['requested_amount'],
        'has_attachment': bool(attachment_filename),
    })
    return jsonify({'message': 'Salary request submitted'})


# ---------------------------------------------------------------------------
# Attachment download
# ---------------------------------------------------------------------------

@salary_bp.route('/uploads/salary_requests/<path:filename>')
@employee_required
def download_salary_attachment(filename):
    if session.get('user_role') != 'admin':
        conn = _db()
        cur  = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT employee_id FROM salary_requests WHERE attachment_filename = %s",
            (filename,)
        )
        row = cur.fetchone()
        cur.close()
        if not row or row['employee_id'] != session['user_id']:
            return jsonify({'error': 'Access denied'}), 403
    return send_from_directory(SALARY_UPLOAD_FOLDER, filename)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _count_pending(conn) -> int:
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM salary_requests WHERE status='pending'")
    (n,) = cur.fetchone()
    cur.close()
    return n


def _calc_total_payroll(conn) -> float:
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT id FROM employees")
    emp_ids = [r['id'] for r in cur.fetchall()]
    cur.close()
    total = 0.0
    for eid in emp_ids:
        s = get_salary_summary(eid, conn)
        if 'error' not in s:
            total += s['net_salary']
    return total


# ---------------------------------------------------------------------------
# Payslip PDF download
# ---------------------------------------------------------------------------

@salary_bp.route('/employee/payslip')
@employee_required
def download_payslip():
    """Generate and download a payslip PDF for the current employee."""
    from flask import make_response
    import sys, os
    # Import payslip generator from project root
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
    from payslip import generate_payslip

    emp_id = session['user_id']
    conn   = _db()

    # Get employee details
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT id, name, email, department, role FROM employees WHERE id = %s", (emp_id,))
    employee = cur.fetchone()
    cur.close()

    if not employee:
        return jsonify({'error': 'Employee not found'}), 404

    # Get salary summary
    summary = get_salary_summary(emp_id, conn)
    if 'error' in summary:
        return jsonify({'error': summary['error']}), 500

    # Determine period (current month/year)
    from datetime import datetime
    period = datetime.now().strftime('%B %Y')

    # Generate PDF
    pdf_bytes = generate_payslip(employee, summary, period)

    # Build safe filename
    safe_name = employee['name'].replace(' ', '_')
    filename  = f"Payslip_{safe_name}_{datetime.now().strftime('%Y_%m')}.pdf"

    response = make_response(pdf_bytes)
    response.headers['Content-Type']        = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'

    _log('DOWNLOAD_PAYSLIP', f'employee_{emp_id}', {'period': period})
    return response
