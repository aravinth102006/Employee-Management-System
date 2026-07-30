# Employee Management System

A comprehensive Employee Management System built using Flask and MySQL for managing employee records, attendance, leave requests, performance reviews, salary management, audit logs, and payslip generation.

## Features

### Employee Management
- Add, update, view, and delete employee records
- Employee profile managements
- Role-based access control (Admin & Employee)

### Attendance Management
- Mark attendance
- Track check-in and check-out times
- View attendance history

### Leave Management
- Apply for leave
- Approve or reject leave requests
- Track leave status

### Performance Management
- Employee performance reviews
- Rating system
- Goal tracking and feedback management

### Salary Management
- Salary components management
- Bonus and deduction handling
- Salary request workflow
- Salary history tracking

### Payslip Generation
- Generate professional PDF payslips
- Download salary reports

### Audit Logging
- Track system activities
- Security and access monitoring
- Administrative action logs

### Dashboard & Analytics
- Employee statistics
- Leave analytics
- Department insights
- Performance overview

---

## Technology Stack

### Backend
- Python
- Flask
- Werkzeug

### Database
- MySQL

### Additional Libraries
- mysql-connector-python
- python-dotenv
- ReportLab

---

## Project Structure

```text
Employee-Management-System/
│
├── app.py
├── payslip.py
├── requirements.txt
├── templates/
├── static/
├── salary/
├── uploads/
└── README.md
```

---

## Database Schema

The system consists of the following main modules:

- Employees
- Attendance
- Leave Applications
- Performance Reviews
- Salary Components
- Salary History
- Salary Requests
- Audit Logs

---

## Installation

### 1. Clone the Repository

```bash
git clone https://github.com/YOUR_USERNAME/employee-management-system.git
cd employee-management-system
```

### 2. Create a Virtual Environment

```bash
python -m venv venv
```

Activate it:

**Windows**

```bash
venv\Scripts\activate
```

**Linux/macOS**

```bash
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Create the Database

```sql
CREATE DATABASE employee_management;
```

### 5. Configure Environment Variables

Create a `.env` file and add your own database credentials.

### 6. Run the Application

```bash
python app.py
```

---

## Demo Credentials

### Admin

```text
Email: admin@company.com
Password: ********
```

### Employee

```text
Email: john@company.com
Password: ********
```

---

## Security Features

- Password hashing
- Session management
- Parameterized SQL queries
- Role-based access control
- Audit logging
- Input validation

---

## Future Enhancements

- Email notifications
- Multi-factor authentication
- Payroll automation
- REST API integration
- Advanced analytics dashboard
- Mobile application support

---

## Author

**Aravinth Ravi**

B.Tech Computer Science Engineering

---

## License

This project is developed for educational and academic purposes.
