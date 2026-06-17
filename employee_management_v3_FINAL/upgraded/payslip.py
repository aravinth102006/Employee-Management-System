"""
Payslip PDF Generator — v3.0
Generates a professional A4 payslip using reportlab.
Called from the salary blueprint route.
"""

import io
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                 Table, TableStyle, HRFlowable)


# ── Brand colours ────────────────────────────────────────────────────────────
PRIMARY   = colors.HexColor('#4f46e5')   # indigo — matches sidebar
LIGHT_BG  = colors.HexColor('#f8f9fa')
SUCCESS   = colors.HexColor('#198754')
DANGER    = colors.HexColor('#dc3545')
MUTED     = colors.HexColor('#6c757d')
WHITE     = colors.white
BLACK     = colors.HexColor('#212529')


def generate_payslip(employee: dict, summary: dict, period: str) -> bytes:
    """
    Build a payslip PDF and return raw bytes.

    Args:
        employee : dict with keys: name, email, department, role, id
        summary  : dict from get_salary_summary() — components, earnings,
                   deductions, net_salary, hourly_rate, performance_score
        period   : string like "March 2026"

    Returns:
        PDF as bytes (send with Flask send_file / make_response)
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18*mm, rightMargin=18*mm,
        topMargin=14*mm,  bottomMargin=14*mm,
    )

    W = A4[0] - 36*mm   # usable width
    story = []

    # ── Header bar ───────────────────────────────────────────────────────────
    header_data = [[
        Paragraph(
            '<font color="white" size="18"><b>Employee Portal</b></font><br/>'
            '<font color="#c7d2fe" size="9">Employee Management System</font>',
            ParagraphStyle('hdr', alignment=TA_LEFT)
        ),
        Paragraph(
            f'<font color="white" size="14"><b>PAY SLIP</b></font><br/>'
            f'<font color="#c7d2fe" size="9">{period}</font>',
            ParagraphStyle('hdr2', alignment=TA_RIGHT)
        ),
    ]]
    header_tbl = Table(header_data, colWidths=[W*0.6, W*0.4])
    header_tbl.setStyle(TableStyle([
        ('BACKGROUND',  (0,0), (-1,-1), PRIMARY),
        ('TOPPADDING',  (0,0), (-1,-1), 10),
        ('BOTTOMPADDING',(0,0),(-1,-1), 10),
        ('LEFTPADDING', (0,0), (0,-1),  12),
        ('RIGHTPADDING',(-1,0),(-1,-1), 12),
        ('VALIGN',      (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(header_tbl)
    story.append(Spacer(1, 6*mm))

    # ── Employee info ─────────────────────────────────────────────────────────
    styles = getSampleStyleSheet()
    label_style = ParagraphStyle('lbl', fontSize=8,  textColor=MUTED,    leading=12)
    value_style = ParagraphStyle('val', fontSize=10, textColor=BLACK,    leading=14, fontName='Helvetica-Bold')
    normal      = ParagraphStyle('nrm', fontSize=9,  textColor=BLACK,    leading=13)

    generated_on = datetime.now().strftime('%d %b %Y, %I:%M %p')

    info_data = [
        [
            Paragraph('EMPLOYEE NAME', label_style),
            Paragraph('DEPARTMENT',    label_style),
            Paragraph('ROLE',          label_style),
            Paragraph('GENERATED ON',  label_style),
        ],
        [
            Paragraph(employee.get('name', '—'),       value_style),
            Paragraph(employee.get('department', '—'), value_style),
            Paragraph(employee.get('role', '—').title(), value_style),
            Paragraph(generated_on,                    value_style),
        ],
        [
            Paragraph('EMPLOYEE ID', label_style),
            Paragraph('EMAIL',       label_style),
            Paragraph('PAY PERIOD',  label_style),
            Paragraph('',            label_style),
        ],
        [
            Paragraph(str(employee.get('id', '—')),    value_style),
            Paragraph(employee.get('email', '—'),      value_style),
            Paragraph(period,                          value_style),
            Paragraph('',                              value_style),
        ],
    ]
    info_tbl = Table(info_data, colWidths=[W/4]*4)
    info_tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,-1), LIGHT_BG),
        ('TOPPADDING',   (0,0), (-1,-1), 4),
        ('BOTTOMPADDING',(0,0), (-1,-1), 4),
        ('LEFTPADDING',  (0,0), (-1,-1), 8),
        ('RIGHTPADDING', (0,0), (-1,-1), 8),
        ('LINEBELOW',    (0,1), (-1,1),  0.5, colors.HexColor('#dee2e6')),
        ('ROUNDEDCORNERS', [3]),
    ]))
    story.append(info_tbl)
    story.append(Spacer(1, 5*mm))

    # ── Earnings table ────────────────────────────────────────────────────────
    story.append(Paragraph('<b>Earnings</b>',
                           ParagraphStyle('sec', fontSize=11, textColor=PRIMARY,
                                          spaceAfter=2, fontName='Helvetica-Bold')))
    story.append(HRFlowable(width=W, thickness=1.5, color=PRIMARY, spaceAfter=3))

    earn_rows = [
        [Paragraph('<b>Component</b>', normal),
         Paragraph('<b>Type</b>',      normal),
         Paragraph('<b>Amount (INR)</b>', ParagraphStyle('rt', fontSize=9, alignment=TA_RIGHT, fontName='Helvetica-Bold'))],
    ]
    components = summary.get('components', [])
    for c in components:
        if c.get('component_type') in ('base', 'allowance', 'bonus'):
            earn_rows.append([
                Paragraph(c.get('label', ''), normal),
                Paragraph(c.get('component_type', '').title(), normal),
                Paragraph(f"Rs. {float(c.get('amount', 0)):,.2f}",
                          ParagraphStyle('ra', fontSize=9, alignment=TA_RIGHT, textColor=SUCCESS)),
            ])

    if len(earn_rows) == 1:
        earn_rows.append([Paragraph('No earnings components', normal), '', ''])

    earn_rows.append([
        Paragraph('<b>Total Earnings</b>', ParagraphStyle('te', fontSize=10, fontName='Helvetica-Bold')),
        '',
        Paragraph(f"<b>Rs. {float(summary.get('earnings', 0)):,.2f}</b>",
                  ParagraphStyle('ter', fontSize=10, alignment=TA_RIGHT,
                                 textColor=SUCCESS, fontName='Helvetica-Bold')),
    ])

    earn_tbl = Table(earn_rows, colWidths=[W*0.5, W*0.2, W*0.3])
    earn_tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,0),   colors.HexColor('#e8e8f0')),
        ('BACKGROUND',   (0,-1),(-1,-1),  colors.HexColor('#d1fae5')),
        ('TOPPADDING',   (0,0), (-1,-1),  5),
        ('BOTTOMPADDING',(0,0), (-1,-1),  5),
        ('LEFTPADDING',  (0,0), (-1,-1),  8),
        ('RIGHTPADDING', (0,0), (-1,-1),  8),
        ('LINEBELOW',    (0,0), (-1,-2),  0.3, colors.HexColor('#dee2e6')),
        ('SPAN',         (0,-1),(1,-1)),
        ('ROWBACKGROUNDS',(0,1),(-1,-2), [WHITE, LIGHT_BG]),
    ]))
    story.append(earn_tbl)
    story.append(Spacer(1, 4*mm))

    # ── Deductions table ──────────────────────────────────────────────────────
    story.append(Paragraph('<b>Deductions</b>',
                           ParagraphStyle('sec2', fontSize=11, textColor=DANGER,
                                          spaceAfter=2, fontName='Helvetica-Bold')))
    story.append(HRFlowable(width=W, thickness=1.5, color=DANGER, spaceAfter=3))

    ded_rows = [
        [Paragraph('<b>Component</b>', normal),
         Paragraph('<b>Type</b>',      normal),
         Paragraph('<b>Amount (INR)</b>', ParagraphStyle('rt2', fontSize=9, alignment=TA_RIGHT, fontName='Helvetica-Bold'))],
    ]
    for c in components:
        if c.get('component_type') == 'deduction':
            ded_rows.append([
                Paragraph(c.get('label', ''), normal),
                Paragraph('Deduction', normal),
                Paragraph(f"Rs. {float(c.get('amount', 0)):,.2f}",
                          ParagraphStyle('ra2', fontSize=9, alignment=TA_RIGHT, textColor=DANGER)),
            ])

    if len(ded_rows) == 1:
        ded_rows.append([Paragraph('No deductions', normal), '', ''])

    ded_rows.append([
        Paragraph('<b>Total Deductions</b>', ParagraphStyle('td', fontSize=10, fontName='Helvetica-Bold')),
        '',
        Paragraph(f"<b>Rs. {float(summary.get('deductions', 0)):,.2f}</b>",
                  ParagraphStyle('tdr', fontSize=10, alignment=TA_RIGHT,
                                 textColor=DANGER, fontName='Helvetica-Bold')),
    ])

    ded_tbl = Table(ded_rows, colWidths=[W*0.5, W*0.2, W*0.3])
    ded_tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,0),   colors.HexColor('#e8e8f0')),
        ('BACKGROUND',   (0,-1),(-1,-1),  colors.HexColor('#fee2e2')),
        ('TOPPADDING',   (0,0), (-1,-1),  5),
        ('BOTTOMPADDING',(0,0), (-1,-1),  5),
        ('LEFTPADDING',  (0,0), (-1,-1),  8),
        ('RIGHTPADDING', (0,0), (-1,-1),  8),
        ('LINEBELOW',    (0,0), (-1,-2),  0.3, colors.HexColor('#dee2e6')),
        ('SPAN',         (0,-1),(1,-1)),
        ('ROWBACKGROUNDS',(0,1),(-1,-2), [WHITE, LIGHT_BG]),
    ]))
    story.append(ded_tbl)
    story.append(Spacer(1, 4*mm))

    # ── Net salary summary box ────────────────────────────────────────────────
    net = float(summary.get('net_salary', 0))
    net_data = [[
        Paragraph('NET MONTHLY SALARY',
                  ParagraphStyle('nlbl', fontSize=11, textColor=WHITE,
                                 fontName='Helvetica-Bold')),
        Paragraph(f'Rs. {net:,.2f}',
                  ParagraphStyle('nval', fontSize=16, textColor=WHITE,
                                 alignment=TA_RIGHT, fontName='Helvetica-Bold')),
    ]]
    net_tbl = Table(net_data, colWidths=[W*0.5, W*0.5])
    net_tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,-1), PRIMARY),
        ('TOPPADDING',   (0,0), (-1,-1), 10),
        ('BOTTOMPADDING',(0,0), (-1,-1), 10),
        ('LEFTPADDING',  (0,0), (0,-1),  12),
        ('RIGHTPADDING', (-1,0),(-1,-1), 12),
        ('VALIGN',       (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(net_tbl)
    story.append(Spacer(1, 5*mm))

    # ── Additional info row ───────────────────────────────────────────────────
    hourly = float(summary.get('hourly_rate', 0))
    perf   = summary.get('performance_score')
    perf_str = f"{perf:.1f} / 100" if perf else 'N/A'

    extra_data = [[
        Paragraph(f'<b>Hourly Rate</b><br/><font size="11">Rs. {hourly:,.2f}/hr</font>',
                  ParagraphStyle('ex', fontSize=9, textColor=BLACK, alignment=TA_CENTER)),
        Paragraph(f'<b>Monthly Hours</b><br/><font size="11">{summary.get("monthly_work_hours", 160)} hrs</font>',
                  ParagraphStyle('ex2', fontSize=9, textColor=BLACK, alignment=TA_CENTER)),
        Paragraph(f'<b>Performance Score</b><br/><font size="11">{perf_str}</font>',
                  ParagraphStyle('ex3', fontSize=9, textColor=BLACK, alignment=TA_CENTER)),
    ]]
    extra_tbl = Table(extra_data, colWidths=[W/3]*3)
    extra_tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,-1), LIGHT_BG),
        ('TOPPADDING',   (0,0), (-1,-1), 8),
        ('BOTTOMPADDING',(0,0), (-1,-1), 8),
        ('LINEAFTER',    (0,0), (1,-1),  0.5, colors.HexColor('#dee2e6')),
        ('ALIGN',        (0,0), (-1,-1), 'CENTER'),
    ]))
    story.append(extra_tbl)
    story.append(Spacer(1, 6*mm))

    # ── Footer ────────────────────────────────────────────────────────────────
    story.append(HRFlowable(width=W, thickness=0.5, color=MUTED))
    story.append(Spacer(1, 2*mm))
    story.append(Paragraph(
        'This is a system-generated payslip and does not require a signature. '
        'For queries contact HR at hr@company.com',
        ParagraphStyle('foot', fontSize=7.5, textColor=MUTED, alignment=TA_CENTER)
    ))

    doc.build(story)
    buf.seek(0)
    return buf.read()
