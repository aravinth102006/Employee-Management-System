"""
Employee Management System - Version 3.0
Upgraded from prototype (v2.1.2 Legacy):
  - Removed MockDB / in-memory fallback entirely
  - Removed PyMongo / MongoDB imports and all bson.ObjectId usage
  - Standardized on MySQL via mysql-connector-python
  - Connection pool via a thread-safe helper (get_db / close_db)
  - All CRUD rewritten as parameterised SQL (no string interpolation)
  - Auto-creates schema on first run (no separate migration step needed)
  - Consistent integer primary keys; no more mixed string / ObjectId IDs
  - Hardened session handling, input validation, and error responses
  - Salary blueprint wired through application factory pattern
"""

from flask import (Flask, render_template, request, redirect,
                   url_for, session, flash, jsonify, send_from_directory, g)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import mysql.connector
from mysql.connector import pooling
import os
from datetime import datetime
import uuid
import functools
from dotenv import load_dotenv
from decimal import Decimal
import json as _json

# Load .env file before anything else
load_dotenv()

class CustomJSONProvider(__import__('flask').json.provider.DefaultJSONProvider):
    """Handle Decimal and date types that MySQL returns."""
    def default(self, o):
        from datetime import date, datetime, timedelta
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, (datetime, date)):
            return o.isoformat()
        if isinstance(o, timedelta):
            total = int(o.total_seconds())
            h, r = divmod(total, 3600)
            m, s = divmod(r, 60)
            return f"{h:02}:{m:02}:{s:02}"
        return super().default(o)


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app():
    app = Flask(__name__)
    app.json_provider_class = CustomJSONProvider
    app.json = CustomJSONProvider(app)
    app.secret_key = os.environ.get('SECRET_KEY', 'change-me-in-production')

    # File upload config
    app.config['UPLOAD_FOLDER'] = 'static/uploads'
    app.config['SALARY_UPLOAD_FOLDER'] = 'static/uploads/salary_requests'
    app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # 5 MB
    app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    os.makedirs(app.config['SALARY_UPLOAD_FOLDER'], exist_ok=True)

    # MySQL connection pool — reads env vars with sensible defaults
    app.config['MYSQL_POOL'] = pooling.MySQLConnectionPool(
        pool_name='emp_pool',
        pool_size=5,
        host=os.environ.get('MYSQL_HOST', 'localhost'),
        port=int(os.environ.get('MYSQL_PORT', 3306)),
        database=os.environ.get('MYSQL_DB', 'employee_management'),
        user=os.environ.get('MYSQL_USER', 'root'),
        password=os.environ.get('MYSQL_PASSWORD', ''),
        autocommit=False,
        connection_timeout=10,
    )

    # ---------------------------------------------------------------------------
    # Per-request DB helper
    # ---------------------------------------------------------------------------

    def get_db():
        """Return a connection from the pool, stored on Flask's g."""
        if 'db_conn' not in g:
            g.db_conn = app.config['MYSQL_POOL'].get_connection()
        return g.db_conn

    def close_db(exc=None):
        conn = g.pop('db_conn', None)
        if conn is not None:
            if exc:
                conn.rollback()
            conn.close()

    app.teardown_appcontext(close_db)

    # Attach helpers to app so blueprints can import them
    app.get_db = get_db

    # ---------------------------------------------------------------------------
    # Schema bootstrap (idempotent)
    # ---------------------------------------------------------------------------

    def init_db():
        """Create tables if they do not exist, then seed demo data."""
        conn = get_db()
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS employees (
                id          INT AUTO_INCREMENT PRIMARY KEY,
                name        VARCHAR(100)  NOT NULL,
                email       VARCHAR(150)  NOT NULL UNIQUE,
                phone       VARCHAR(20)   DEFAULT '',
                department  VARCHAR(80)   DEFAULT 'General',
                role        ENUM('admin','employee') DEFAULT 'employee',
                password    VARCHAR(256)  NOT NULL,
                photo       VARCHAR(255)  DEFAULT NULL,
                created_at  DATETIME      DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS leave_applications (
                id          INT AUTO_INCREMENT PRIMARY KEY,
                employee_id INT           NOT NULL,
                from_date   DATE          NOT NULL,
                to_date     DATE          NOT NULL,
                leave_type  VARCHAR(60)   NOT NULL,
                reason      TEXT          NOT NULL,
                status      ENUM('Pending','Approved','Rejected') DEFAULT 'Pending',
                applied_at  DATETIME      DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id          INT AUTO_INCREMENT PRIMARY KEY,
                employee_id INT           NOT NULL,
                date        DATE          NOT NULL,
                status      ENUM('Present','Absent','Half-Day') DEFAULT 'Present',
                check_in    TIME          DEFAULT NULL,
                check_out   TIME          DEFAULT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS performance_reviews (
                id                      INT AUTO_INCREMENT PRIMARY KEY,
                employee_id             INT          NOT NULL,
                reviewer_id             INT          NOT NULL,
                rating                  TINYINT      NOT NULL CHECK (rating BETWEEN 1 AND 5),
                goals_achieved          TEXT,
                strengths               TEXT,
                areas_for_improvement   TEXT,
                comments                TEXT,
                review_period           VARCHAR(20),
                created_at              DATETIME     DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE,
                FOREIGN KEY (reviewer_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id          INT AUTO_INCREMENT PRIMARY KEY,
                action      VARCHAR(80)  NOT NULL,
                target      VARCHAR(120),
                actor_id    INT          DEFAULT NULL,
                actor_name  VARCHAR(100),
                actor_email VARCHAR(150),
                details     JSON,
                ip_address  VARCHAR(45),
                timestamp   DATETIME     DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_timestamp (timestamp)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS salary_components (
                id              INT AUTO_INCREMENT PRIMARY KEY,
                employee_id     INT           NOT NULL,
                component_type  ENUM('base','allowance','bonus','deduction') NOT NULL,
                label           VARCHAR(100)  NOT NULL,
                amount          DECIMAL(12,2) NOT NULL,
                effective_from  DATE          NOT NULL,
                effective_to    DATE          DEFAULT NULL,
                created_by      INT           DEFAULT NULL,
                created_at      DATETIME      DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS salary_history (
                id                  INT AUTO_INCREMENT PRIMARY KEY,
                employee_id         INT           NOT NULL,
                components_snapshot JSON,
                net_amount          DECIMAL(12,2),
                period_start        DATE,
                period_end          DATE,
                generated_at        DATETIME      DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS salary_requests (
                id                  INT AUTO_INCREMENT PRIMARY KEY,
                employee_id         INT           NOT NULL,
                request_type        ENUM('hike','bonus') NOT NULL,
                requested_amount    DECIMAL(12,2) NOT NULL,
                reason              TEXT          NOT NULL,
                attachment_filename VARCHAR(255)  DEFAULT NULL,
                status              ENUM('pending','approved','rejected') DEFAULT 'pending',
                admin_response      TEXT          DEFAULT NULL,
                created_at          DATETIME      DEFAULT CURRENT_TIMESTAMP,
                resolved_at         DATETIME      DEFAULT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        conn.commit()

        # Seed demo data only if no employees exist
        cur.execute("SELECT COUNT(*) FROM employees")
        (count,) = cur.fetchone()
        if count == 0:
            _seed_demo_data(cur, conn)

        cur.close()

    def _seed_demo_data(cur, conn):
        """Insert demo admin + employee with sample records."""
        import json as _json

        cur.execute(
            "INSERT INTO employees (name, email, phone, department, role, password) VALUES (%s,%s,%s,%s,%s,%s)",
            ('Admin User', 'admin@company.com', '1234567890', 'IT', 'admin',
             generate_password_hash('123456'))
        )
        admin_id = cur.lastrowid

        cur.execute(
            "INSERT INTO employees (name, email, phone, department, role, password) VALUES (%s,%s,%s,%s,%s,%s)",
            ('John Doe', 'john@company.com', '0987654321', 'HR', 'employee',
             generate_password_hash('654321'))
        )
        emp_id = cur.lastrowid

        # Leave applications
        cur.execute(
            "INSERT INTO leave_applications (employee_id, from_date, to_date, leave_type, reason, status) VALUES (%s,%s,%s,%s,%s,%s)",
            (emp_id, '2025-10-15', '2025-10-17', 'Sick Leave', 'Medical appointment', 'Approved')
        )
        cur.execute(
            "INSERT INTO leave_applications (employee_id, from_date, to_date, leave_type, reason, status) VALUES (%s,%s,%s,%s,%s,%s)",
            (emp_id, '2025-10-20', '2025-10-22', 'Personal Leave', 'Family event', 'Pending')
        )

        # Performance reviews
        for rating, period, comment in [
            (4, 'Q3 2025', 'John has shown consistent performance and growth this quarter.'),
            (5, 'Q2 2025', 'Outstanding performance this quarter. John is a valuable asset.'),
        ]:
            cur.execute("""
                INSERT INTO performance_reviews
                    (employee_id, reviewer_id, rating, goals_achieved, strengths,
                     areas_for_improvement, comments, review_period)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """, (emp_id, admin_id, rating,
                  'Completed all Q deliverables.',
                  'Strong technical skills, good communication.',
                  'Could improve time management.',
                  comment, period))

        # Salary components
        components = [
            (admin_id, 'base',      'Base Salary',          80000, '2025-01-01', admin_id),
            (admin_id, 'allowance', 'Transport Allowance',   5000, '2025-01-01', admin_id),
            (emp_id,   'base',      'Base Salary',          50000, '2025-01-01', admin_id),
            (emp_id,   'allowance', 'Transport Allowance',   3000, '2025-01-01', admin_id),
            (emp_id,   'deduction', 'Tax Deduction',         5000, '2025-01-01', admin_id),
        ]
        for eid, ctype, label, amount, eff_from, created_by in components:
            cur.execute("""
                INSERT INTO salary_components
                    (employee_id, component_type, label, amount, effective_from, created_by)
                VALUES (%s,%s,%s,%s,%s,%s)
            """, (eid, ctype, label, amount, eff_from, created_by))

        # Salary requests
        for rtype, amount, reason in [
            ('hike',  5000, 'I have been working hard and contributing significantly to the team.'),
            ('bonus', 10000, 'Successfully completed the major project ahead of schedule.'),
        ]:
            cur.execute("""
                INSERT INTO salary_requests (employee_id, request_type, requested_amount, reason)
                VALUES (%s,%s,%s,%s)
            """, (emp_id, rtype, amount, reason))

        conn.commit()
        print("Demo data seeded — admin@company.com/123456 · john@company.com/654321")

    # ---------------------------------------------------------------------------
    # Utility helpers
    # ---------------------------------------------------------------------------

    def allowed_file(filename):
        ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        return ext in app.config['ALLOWED_EXTENSIONS']

    def save_employee_photo(file, employee_id):
        if file and allowed_file(file.filename):
            ext = file.filename.rsplit('.', 1)[1].lower()
            filename = f"employee_{employee_id}_{uuid.uuid4().hex}.{ext}"
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            return filename
        return None

    def delete_employee_photo(filename):
        if filename:
            path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            if os.path.exists(path):
                os.remove(path)

    # ---------------------------------------------------------------------------
    # Audit logging
    # ---------------------------------------------------------------------------

    def log_audit_event(action, target, actor_id, details=None):
        import json as _json
        try:
            conn = get_db()
            cur = conn.cursor(dictionary=True)
            actor_name = actor_email = None
            if actor_id:
                cur.execute("SELECT name, email FROM employees WHERE id = %s", (actor_id,))
                row = cur.fetchone()
                if row:
                    actor_name = row['name']
                    actor_email = row['email']
            cur.execute("""
                INSERT INTO audit_logs (action, target, actor_id, actor_name, actor_email, details, ip_address)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, (action, target, actor_id, actor_name, actor_email,
                  _json.dumps(details or {}),
                  request.remote_addr if request else None))
            conn.commit()
            cur.close()
        except Exception as exc:
            print(f"Audit log error: {exc}")

    # ---------------------------------------------------------------------------
    # Auth decorators
    # ---------------------------------------------------------------------------

    def login_required(f):
        @functools.wraps(f)
        def wrapped(*args, **kwargs):
            if 'user_id' not in session:
                flash('Please login first.', 'error')
                return redirect(url_for('login'))
            return f(*args, **kwargs)
        return wrapped

    def admin_required(f):
        @functools.wraps(f)
        def wrapped(*args, **kwargs):
            if 'user_id' not in session:
                flash('Please login first.', 'error')
                return redirect(url_for('login'))
            if session.get('user_role') != 'admin':
                flash('Admin privileges required.', 'error')
                log_audit_event('UNAUTHORIZED_ACCESS', f.__name__, session.get('user_id'))
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return wrapped

    # Expose on app so salary blueprint can reuse
    app.login_required = login_required
    app.admin_required = admin_required
    app.log_audit_event = log_audit_event

    # ---------------------------------------------------------------------------
    # Routes — Auth
    # ---------------------------------------------------------------------------

    @app.route('/')
    def index():
        return redirect(url_for('dashboard') if 'user_id' in session else url_for('login'))

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if request.method == 'POST':
            email    = request.form.get('email', '').strip()
            password = request.form.get('password', '')
            if not email or not password:
                flash('Email and password are required.', 'error')
                return render_template('login.html')

            conn = get_db()
            cur  = conn.cursor(dictionary=True)
            cur.execute("SELECT * FROM employees WHERE email = %s", (email,))
            user = cur.fetchone()
            cur.close()

            if user and check_password_hash(user['password'], password):
                session.clear()
                session['user_id']   = user['id']
                session['user_name'] = user['name']
                session['user_role'] = user['role']
                flash('Login successful!', 'success')
                return redirect(url_for('dashboard'))
            flash('Invalid email or password.', 'error')
        return render_template('login.html')

    @app.route('/logout')
    def logout():
        session.clear()
        flash('Logged out successfully.', 'info')
        return redirect(url_for('login'))

    @app.route('/register', methods=['POST'])
    def register():
        name     = request.form.get('name', '').strip()
        email    = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        if not name or not email or not password:
            flash('All fields are required.', 'error')
            return redirect(url_for('login'))

        conn = get_db()
        cur  = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO employees (name, email, role, password) VALUES (%s,%s,'employee',%s)",
                (name, email, generate_password_hash(password))
            )
            conn.commit()
            flash('Registration successful! Please login.', 'success')
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash('Email already registered.', 'error')
        finally:
            cur.close()
        return redirect(url_for('login'))

    # ---------------------------------------------------------------------------
    # Routes — Dashboard
    # ---------------------------------------------------------------------------

    @app.route('/dashboard')
    @login_required
    def dashboard():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)

        cur.execute("SELECT COUNT(*) AS cnt FROM employees")
        total_employees = cur.fetchone()['cnt']

        cur.execute("SELECT COUNT(*) AS cnt FROM leave_applications WHERE status = 'Pending'")
        pending_leaves = cur.fetchone()['cnt']

        cur.execute("""
            SELECT la.*, e.name AS employee_name
            FROM   leave_applications la
            JOIN   employees e ON e.id = la.employee_id
            ORDER  BY la.applied_at DESC
            LIMIT  5
        """)
        recent_leaves = cur.fetchall()
        cur.close()

        return render_template('dashboard.html',
                               total_employees=total_employees,
                               pending_leaves=pending_leaves,
                               recent_leaves=recent_leaves)

    # ---------------------------------------------------------------------------
    # Routes — Employees (admin)
    # ---------------------------------------------------------------------------

    @app.route('/employees')
    @admin_required
    def employees():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT id, name, email, phone, department, role, photo, created_at FROM employees")
        emp_list = cur.fetchall()
        cur.close()
        log_audit_event('VIEW_EMPLOYEES', 'employee_list', session['user_id'])
        return render_template('employees.html', employees=emp_list)

    @app.route('/add_employee', methods=['POST'])
    @admin_required
    def add_employee():
        data = request.get_json() or {}
        required = ('name', 'email', 'phone', 'department', 'role', 'password')
        if not all(data.get(f) for f in required):
            return jsonify({'error': 'All fields are required'}), 400

        conn = get_db()
        cur  = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO employees (name, email, phone, department, role, password) VALUES (%s,%s,%s,%s,%s,%s)",
                (data['name'], data['email'], data['phone'], data['department'],
                 data['role'], generate_password_hash(data['password']))
            )
            conn.commit()
            new_id = cur.lastrowid
        except mysql.connector.IntegrityError:
            conn.rollback()
            return jsonify({'error': 'Email already exists'}), 400
        finally:
            cur.close()

        log_audit_event('ADD_EMPLOYEE', f'employee_{new_id}', session['user_id'], {
            'name': data['name'], 'email': data['email'],
            'department': data['department'], 'role': data['role']
        })
        return jsonify({'message': 'Employee added successfully', 'id': new_id})

    @app.route('/update_employee/<int:employee_id>', methods=['POST'])
    @admin_required
    def update_employee(employee_id):
        data = request.get_json() or {}
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM employees WHERE id = %s", (employee_id,))
        current = cur.fetchone()
        if not current:
            cur.close()
            return jsonify({'error': 'Employee not found'}), 404

        fields = ['name', 'email', 'phone', 'department', 'role']
        updates = {f: data.get(f, current[f]) for f in fields}

        if data.get('password'):
            updates['password'] = generate_password_hash(data['password'])

        try:
            if data.get('password'):
                cur.execute("""
                    UPDATE employees
                    SET name=%s, email=%s, phone=%s, department=%s, role=%s, password=%s
                    WHERE id=%s
                """, (updates['name'], updates['email'], updates['phone'],
                      updates['department'], updates['role'], updates['password'], employee_id))
            else:
                cur.execute("""
                    UPDATE employees
                    SET name=%s, email=%s, phone=%s, department=%s, role=%s
                    WHERE id=%s
                """, (updates['name'], updates['email'], updates['phone'],
                      updates['department'], updates['role'], employee_id))
            conn.commit()
        except mysql.connector.IntegrityError:
            conn.rollback()
            cur.close()
            return jsonify({'error': 'Email already exists'}), 400
        finally:
            cur.close()

        log_audit_event('UPDATE_EMPLOYEE', f'employee_{employee_id}', session['user_id'], updates)
        return jsonify({'message': 'Employee updated successfully'})

    @app.route('/delete_employee/<int:employee_id>', methods=['POST'])
    @admin_required
    def delete_employee(employee_id):
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT id, name, email, role, department FROM employees WHERE id = %s", (employee_id,))
        emp = cur.fetchone()
        if not emp:
            cur.close()
            return jsonify({'error': 'Employee not found'}), 404
        if emp['role'] == 'admin':
            cur.close()
            return jsonify({'error': 'Cannot delete admin accounts'}), 403

        cur.execute("DELETE FROM employees WHERE id = %s", (employee_id,))
        conn.commit()
        cur.close()

        log_audit_event('DELETE_EMPLOYEE', f'employee_{employee_id}', session['user_id'], {
            'name': emp['name'], 'email': emp['email'],
            'department': emp['department'], 'role': emp['role']
        })
        return jsonify({'message': 'Employee deleted successfully'})

    # ---------------------------------------------------------------------------
    # Routes — Personal Info
    # ---------------------------------------------------------------------------

    @app.route('/personal_info')
    @login_required
    def personal_info():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT id, name, email, phone, department, role, photo, created_at FROM employees WHERE id = %s",
            (session['user_id'],)
        )
        employee = cur.fetchone()
        cur.close()
        if not employee:
            flash('Employee record not found.', 'error')
            return redirect(url_for('dashboard'))
        return render_template('personal_info.html', employee=employee)

    # ---------------------------------------------------------------------------
    # Routes — Attendance
    # ---------------------------------------------------------------------------

    @app.route('/attendance')
    @login_required
    def attendance():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT * FROM attendance WHERE employee_id = %s ORDER BY date DESC",
            (session['user_id'],)
        )
        records = cur.fetchall()
        cur.close()
        return render_template('attendance.html', attendance_records=records)

    @app.route('/add_attendance', methods=['POST'])
    @login_required
    def add_attendance():
        data = request.get_json() or {}
        conn = get_db()
        cur  = conn.cursor()
        cur.execute(
            "INSERT INTO attendance (employee_id, date, status, check_in, check_out) VALUES (%s,%s,%s,%s,%s)",
            (session['user_id'], data.get('date'), data.get('status'),
             data.get('check_in'), data.get('check_out'))
        )
        conn.commit()
        cur.close()
        return jsonify({'message': 'Attendance recorded'})

    # ---------------------------------------------------------------------------
    # Routes — Leave
    # ---------------------------------------------------------------------------

    @app.route('/leave_application', methods=['GET', 'POST'])
    @login_required
    def leave_application():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)

        if request.method == 'POST':
            from_date  = request.form.get('from_date')
            to_date    = request.form.get('to_date')
            leave_type = request.form.get('leave_type')
            reason     = request.form.get('reason', '').strip()
            if not all([from_date, to_date, leave_type, reason]):
                flash('All leave fields are required.', 'error')
            else:
                cur.execute("""
                    INSERT INTO leave_applications (employee_id, from_date, to_date, leave_type, reason)
                    VALUES (%s,%s,%s,%s,%s)
                """, (session['user_id'], from_date, to_date, leave_type, reason))
                conn.commit()
                flash('Leave application submitted.', 'success')
            cur.close()
            return redirect(url_for('leave_application'))

        cur.execute(
            "SELECT * FROM leave_applications WHERE employee_id = %s ORDER BY applied_at DESC",
            (session['user_id'],)
        )
        user_leaves = cur.fetchall()
        cur.close()
        return render_template('leave_application.html', user_leaves=user_leaves)

    @app.route('/leave_management')
    @admin_required
    def leave_management():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT la.*, e.name AS employee_name, e.email AS employee_email
            FROM   leave_applications la
            JOIN   employees e ON e.id = la.employee_id
            ORDER  BY la.applied_at DESC
        """)
        applications = cur.fetchall()
        cur.close()
        log_audit_event('VIEW_LEAVE_MANAGEMENT', 'leave_applications', session['user_id'])
        return render_template('leave_management.html', leave_applications=applications)

    @app.route('/approve_leave/<int:leave_id>')
    @admin_required
    def approve_leave(leave_id):
        conn = get_db()
        cur  = conn.cursor()
        cur.execute(
            "UPDATE leave_applications SET status='Approved' WHERE id = %s",
            (leave_id,)
        )
        conn.commit()
        cur.close()
        if cur.rowcount:
            flash('Leave approved.', 'success')
            log_audit_event('APPROVE_LEAVE', f'leave_{leave_id}', session['user_id'])
        else:
            flash('Leave application not found.', 'error')
        return redirect(url_for('leave_management'))

    @app.route('/reject_leave/<int:leave_id>')
    @admin_required
    def reject_leave(leave_id):
        conn = get_db()
        cur  = conn.cursor()
        cur.execute(
            "UPDATE leave_applications SET status='Rejected' WHERE id = %s",
            (leave_id,)
        )
        conn.commit()
        cur.close()
        if cur.rowcount:
            flash('Leave rejected.', 'info')
            log_audit_event('REJECT_LEAVE', f'leave_{leave_id}', session['user_id'])
        else:
            flash('Leave application not found.', 'error')
        return redirect(url_for('leave_management'))

    # ---------------------------------------------------------------------------
    # Routes — Finance (static sample — replace with real data as needed)
    # ---------------------------------------------------------------------------

    @app.route('/finance')
    @login_required
    def finance():
        finance_data = [
            {'component': 'Base Pay',   'amount': 70000, 'effective_from': '2025-01-01'},
            {'component': 'Bonus',       'amount':  5000, 'effective_from': '2025-06-01'},
            {'component': 'Deductions', 'amount': -1200, 'effective_from': '2025-02-01'},
        ]
        return render_template('finance.html', finance_data=finance_data)

    # ---------------------------------------------------------------------------
    # Routes — Projects (static sample)
    # ---------------------------------------------------------------------------

    @app.route('/projects')
    @login_required
    def projects():
        sample_projects = [
            {'id': 'P-001', 'name': 'Website Redesign',   'owner': 'John Doe',    'status': 'Active'},
            {'id': 'P-002', 'name': 'Mobile App',          'owner': 'Jane Smith',  'status': 'Completed'},
            {'id': 'P-003', 'name': 'Database Migration',  'owner': 'Bob Johnson', 'status': 'Planning'},
        ]
        return render_template('projects.html', projects=sample_projects)

    # ---------------------------------------------------------------------------
    # Routes — Performance
    # ---------------------------------------------------------------------------

    @app.route('/performance')
    @admin_required
    def performance():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT id, name, email, department, role, photo FROM employees")
        emp_list = cur.fetchall()

        for emp in emp_list:
            cur.execute(
                "SELECT * FROM performance_reviews WHERE employee_id = %s ORDER BY created_at DESC",
                (emp['id'],)
            )
            reviews = cur.fetchall()
            emp['reviews'] = reviews
            emp['average_rating'] = (
                round(sum(r['rating'] for r in reviews) / len(reviews), 1) if reviews else 0
            )

        cur.close()
        log_audit_event('VIEW_PERFORMANCE', 'performance_dashboard', session['user_id'])
        return render_template('performance.html', employees=emp_list)

    @app.route('/add_performance_review', methods=['POST'])
    @admin_required
    def add_performance_review():
        data = request.get_json() or {}
        required = ('employee_id', 'rating', 'goals_achieved', 'strengths',
                    'areas_for_improvement', 'comments', 'review_period')
        missing = [f for f in required if not data.get(f)]
        if missing:
            return jsonify({'error': f'Missing fields: {", ".join(missing)}'}), 400

        rating = int(data['rating'])
        if not (1 <= rating <= 5):
            return jsonify({'error': 'Rating must be 1–5'}), 400

        conn = get_db()
        cur  = conn.cursor()
        cur.execute("""
            INSERT INTO performance_reviews
                (employee_id, reviewer_id, rating, goals_achieved, strengths,
                 areas_for_improvement, comments, review_period)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        """, (data['employee_id'], session['user_id'], rating,
              data['goals_achieved'], data['strengths'],
              data['areas_for_improvement'], data['comments'], data['review_period']))
        conn.commit()
        cur.close()

        log_audit_event('ADD_PERFORMANCE_REVIEW', f'employee_{data["employee_id"]}',
                        session['user_id'], {'rating': rating, 'period': data['review_period']})
        return jsonify({'message': 'Performance review added'})

    @app.route('/get_performance_reviews/<int:employee_id>')
    @admin_required
    def get_performance_reviews(employee_id):
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT pr.*, e.name AS reviewer_name
            FROM   performance_reviews pr
            JOIN   employees e ON e.id = pr.reviewer_id
            WHERE  pr.employee_id = %s
            ORDER  BY pr.created_at DESC
        """, (employee_id,))
        reviews = cur.fetchall()
        cur.close()
        # Serialise datetime objects
        for r in reviews:
            for k, v in r.items():
                if isinstance(v, datetime):
                    r[k] = v.isoformat()
        return jsonify(reviews)

    # ---------------------------------------------------------------------------
    # Routes — Analytics
    # ---------------------------------------------------------------------------

    @app.route('/analytics')
    @admin_required
    def analytics():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)

        cur.execute("SELECT id, name, email, department, role FROM employees")
        emp_list = cur.fetchall()

        departments = {}
        for emp in emp_list:
            dept = emp.get('department', 'Unknown')
            if dept not in departments:
                departments[dept] = {'count': 0, 'employees': [], 'total_rating': 0, 'review_count': 0}
            departments[dept]['count'] += 1
            departments[dept]['employees'].append(emp)

            cur.execute("SELECT rating FROM performance_reviews WHERE employee_id = %s", (emp['id'],))
            for row in cur.fetchall():
                departments[dept]['total_rating'] += row['rating']
                departments[dept]['review_count'] += 1

        for dept, info in departments.items():
            info['avg_rating'] = round(info['total_rating'] / info['count'], 1) if info['count'] else 0

        # Leave stats
        leave_stats = {}
        for dept, info in departments.items():
            emp_ids = [e['id'] for e in info['employees']]
            leave_stats[dept] = {'total_leaves': 0, 'approved_leaves': 0, 'pending_leaves': 0, 'rejected_leaves': 0}
            if emp_ids:
                fmt = ','.join(['%s'] * len(emp_ids))
                cur.execute(f"SELECT status FROM leave_applications WHERE employee_id IN ({fmt})", emp_ids)
                for row in cur.fetchall():
                    leave_stats[dept]['total_leaves'] += 1
                    key = f"{row['status'].lower()}_leaves"
                    leave_stats[dept][key] = leave_stats[dept].get(key, 0) + 1

        # Attendance stats
        attendance_stats = {}
        for dept, info in departments.items():
            emp_ids = [e['id'] for e in info['employees']]
            attendance_stats[dept] = {'total_records': 0, 'present_days': 0, 'absent_days': 0}
            if emp_ids:
                fmt = ','.join(['%s'] * len(emp_ids))
                cur.execute(f"SELECT status FROM attendance WHERE employee_id IN ({fmt})", emp_ids)
                for row in cur.fetchall():
                    attendance_stats[dept]['total_records'] += 1
                    if row['status'] == 'Present':
                        attendance_stats[dept]['present_days'] += 1
                    else:
                        attendance_stats[dept]['absent_days'] += 1

        cur.close()
        log_audit_event('VIEW_ANALYTICS', 'analytics_dashboard', session['user_id'])
        return render_template('analytics.html',
                               departments=departments,
                               leave_stats=leave_stats,
                               attendance_stats=attendance_stats)

    # ---------------------------------------------------------------------------
    # Routes — Audit Logs
    # ---------------------------------------------------------------------------

    @app.route('/audit_logs')
    @admin_required
    def audit_logs():
        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT 100")
        logs = cur.fetchall()
        cur.close()
        log_audit_event('VIEW_AUDIT_LOGS', 'audit_logs', session['user_id'])
        return render_template('audit_logs.html', logs=logs)

    # ---------------------------------------------------------------------------
    # Routes — Photo upload
    # ---------------------------------------------------------------------------

    @app.route('/uploads/<path:filename>')
    def uploaded_file(filename):
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

    @app.route('/upload_photo', methods=['POST'])
    @login_required
    def upload_photo():
        if 'photo' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['photo']
        if not file or file.filename == '':
            return jsonify({'error': 'No file selected'}), 400
        if not allowed_file(file.filename):
            return jsonify({'error': 'Invalid file type'}), 400

        conn = get_db()
        cur  = conn.cursor(dictionary=True)
        cur.execute("SELECT photo FROM employees WHERE id = %s", (session['user_id'],))
        emp = cur.fetchone()
        if not emp:
            cur.close()
            return jsonify({'error': 'Employee not found'}), 404

        filename = save_employee_photo(file, session['user_id'])
        if not filename:
            cur.close()
            return jsonify({'error': 'Failed to save file'}), 500

        if emp.get('photo'):
            delete_employee_photo(emp['photo'])

        cur.execute("UPDATE employees SET photo = %s WHERE id = %s",
                    (filename, session['user_id']))
        conn.commit()
        cur.close()

        log_audit_event('UPLOAD_PHOTO', f'employee_{session["user_id"]}',
                        session['user_id'], {'filename': filename})
        return jsonify({
            'message': 'Photo uploaded successfully',
            'filename': filename,
            'url': url_for('uploaded_file', filename=filename)
        })

    # ---------------------------------------------------------------------------
    # Register salary blueprint
    # ---------------------------------------------------------------------------

    from salary.routes import salary_bp, init_salary_module
    init_salary_module(app)
    app.register_blueprint(salary_bp, url_prefix='/salary')

    # ---------------------------------------------------------------------------
    # Bootstrap DB & return app
    # ---------------------------------------------------------------------------

    with app.app_context():
        try:
            init_db()
            print("Database schema verified.")
        except Exception as e:
            print(f"[WARNING] DB init failed: {e}")
            print("Ensure MySQL is running and MYSQL_* env vars are set.")

    return app


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

app = create_app()

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
