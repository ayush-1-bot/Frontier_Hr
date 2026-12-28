# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

"""Monthly Attendance Sheet that says which leave, and whether it was paid.

hrms prints L for every leave and HD/P for every half day. Here the cell
carries the leave type's own code (EL, CL, LWP) and a half day names both
halves: EL/P is half Earned Leave, half present.

hrms's report still builds the grid; only the cells above are replaced, so its
filters, permissions, holidays and shift rows are not duplicated here.
"""

from collections import Counter

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt
from frappe.utils.nestedset import get_descendants_of
from hrms.hr.report.monthly_attendance_sheet.monthly_attendance_sheet import (
	execute as monthly_attendance_sheet,
)
from hrms.hr.report.monthly_attendance_sheet.monthly_attendance_sheet import (
	get_date_range_from_filters,
	status_map,
)

PAID, PARTLY_PAID, UNPAID = "Paid", "Partly Paid", "Unpaid"

TOTALS = (
	("Present Days", "present_days"),
	("Paid Leave", "paid_leave"),
	("Unpaid Leave", "unpaid_leave"),
	("Absent Days", "absent_days"),
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns, data, message, chart = monthly_attendance_sheet(filters)
	# The summarized view already has a column per leave type.
	if not data or cint(filters.summarized_view):
		return columns, data, message, chart

	leave_types = _leave_types()
	attendance = _attendance(data, filters)
	_fill_cells(data, attendance, leave_types)
	_fill_totals(data, attendance, leave_types)
	columns += [
		{"label": _(label), "fieldname": fieldname, "fieldtype": "Float", "precision": 1, "width": 110}
		for label, fieldname in TOTALS
	]
	return columns, data, _legend(attendance, leave_types), chart


def _leave_types():
	"""{leave type: code, kind, paid share of a day}"""
	rows = frappe.get_all(
		"Leave Type",
		fields=["name", "is_lwp", "is_ppl", "fraction_of_daily_salary_per_leave"],
		order_by="name",
	)
	codes = leave_codes([row.name for row in rows])
	for row in rows:
		row.code = codes[row.name]
		if row.is_lwp:
			row.kind, row.paid_share = UNPAID, 0.0
		elif row.is_ppl:
			row.kind, row.paid_share = PARTLY_PAID, flt(row.fraction_of_daily_salary_per_leave)
		else:
			row.kind, row.paid_share = PAID, 1.0
	return {row.name: row for row in rows}


def leave_codes(names):
	"""Initials per leave type: Earned Leave is EL, Leave Without Pay is LWP.

	Types whose initials clash, with each other or with a status code such as
	P, take more letters of the first word until they differ: Sick Leave and
	Short Leave become SIL and SHL.
	"""
	reserved = {*status_map.values(), "HD"}
	words = {name: name.replace("-", " ").split() or [name] for name in names}

	def code(name, letters):
		first, *rest = words[name]
		return (first[:letters] + "".join(word[0] for word in rest)).upper()

	codes = {name: code(name, 1) for name in names}
	for letters in range(2, max((len(w[0]) for w in words.values()), default=1) + 1):
		used = Counter(codes.values())
		clashing = [name for name in names if used[codes[name]] > 1 or codes[name] in reserved]
		if not clashing:
			break
		for name in clashing:
			codes[name] = code(name, letters)
	return codes


def _attendance(data, filters):
	companies = [filters.company]
	if cint(filters.include_company_descendants):
		companies += get_descendants_of("Company", filters.company)

	return frappe.get_list(
		"Attendance",
		filters={
			"docstatus": 1,
			"employee": ["in", list({row["employee"] for row in data if row.get("employee")})],
			"company": ["in", companies],
			"attendance_date": ["between", get_date_range_from_filters(filters)],
		},
		fields=["employee", "attendance_date", "shift", "status", "half_day_status", "leave_type"],
		limit_page_length=0,
	)


def _fill_cells(data, attendance, leave_types):
	full_days, half_days = {}, {}
	for day in attendance:
		fieldname = day.attendance_date.strftime("%d-%m-%Y")
		if day.status == "On Leave":
			# hrms repeats a full day's leave on each of the employee's shift rows.
			full_days.setdefault(day.employee, {})[fieldname] = day
		elif day.status == "Half Day":
			half_days.setdefault((day.employee, day.shift or ""), {})[fieldname] = day

	for row in data:
		employee = row.get("employee")
		# Read by the formatter, which cannot tell from a code whether it is paid.
		row["leave_kinds"] = {}
		days = half_days.get((employee, row.get("shift") or ""), {}) | full_days.get(employee, {})
		for fieldname, day in days.items():
			leave_type = leave_types.get(day.leave_type)
			row[fieldname] = _cell(day, leave_type)
			if leave_type:
				row["leave_kinds"][fieldname] = leave_type.kind


def _cell(day, leave_type):
	if day.status == "On Leave":
		return leave_type.code if leave_type else status_map["On Leave"]
	other_half = {"Present": "P", "Absent": "A"}.get(day.half_day_status)
	first_half = leave_type.code if leave_type else "HD"
	return f"{first_half}/{other_half}" if other_half else first_half


def _fill_totals(data, attendance, leave_types):
	"""Same counting as hrms's summarized view, with leave split by pay."""
	totals = {}
	for day in attendance:
		total = totals.setdefault(day.employee, dict.fromkeys((field for _label, field in TOTALS), 0.0))
		is_half_day = day.status == "Half Day"
		portion = 0.5 if is_half_day else 1.0

		if day.status == "On Leave" or (is_half_day and day.leave_type):
			leave_type = leave_types.get(day.leave_type)
			paid = portion * (leave_type.paid_share if leave_type else 1.0)
			total["paid_leave"] += paid
			total["unpaid_leave"] += portion - paid
		elif day.status == "Absent":
			total["absent_days"] += portion
		else:
			total["present_days"] += portion

		if is_half_day:
			total["absent_days" if day.half_day_status == "Absent" else "present_days"] += portion

	for row in data:
		# Once per employee: a second shift row would count the days again.
		row.update(totals.pop(row.get("employee"), {}))


def _legend(attendance, leave_types):
	items = [(abbr, _(status)) for status, abbr in status_map.items() if abbr != status_map["On Leave"]]
	used = sorted({day.leave_type for day in attendance if day.leave_type in leave_types})
	items += [
		(leave_types[name].code, "{0} ({1})".format(_(name), _(leave_types[name].kind))) for name in used
	]
	if used:
		code = leave_types[used[0]].code
		items.append((f"{code}/P", _("Half day leave, other half present")))
		items.append((f"{code}/A", _("Half day leave, other half absent")))
	return " &nbsp; ".join(f"<b>{escape_html(code)}</b> {escape_html(text)}" for code, text in items)
