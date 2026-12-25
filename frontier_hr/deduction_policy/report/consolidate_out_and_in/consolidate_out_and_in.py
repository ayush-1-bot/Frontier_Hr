# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

"""One row per employee: time owed, time given back, and what was settled.

Everything here is read from fields the Attendance save already wrote, not
re-derived from punches and shift clocks. `custom_late_coming_minutes` and its
raw twin are the grace-aware pair, `custom_early_ot_minutes` and
`custom_late_ot_minutes` are the early arrival and late stay, and
`custom_deduction_minutes` is what the deduction policy actually took. Reading
them means this report and the payroll always agree, and it needs no join to
Shift Type and no clock arithmetic.

Lateness is shown gross, deducted and net, side by side, so a figure already
settled against leave or working hours is never charged twice while still
being visible.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, format_duration, get_datetime, getdate

from frontier_hr.short_leave.api import bulk_balance

# An Attendance whose whole day rests on a single punch has no measured pair:
# the device writes that punch into `in_time` whichever end of the day it came
# from, so an evening-only checkout would otherwise read as an arrival hours
# after the shift began. The punch is placed by whichever end of the shift it
# is nearer to -- near the start it is an arrival and counts as late coming,
# near the end it is a departure and counts as early going or late exit. The
# other half of that day stays unknown and is not guessed at.
UNPLACEABLE = "one punch, no shift to place it against"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("from_date") or not filters.get("to_date"):
		frappe.throw(_("From Date and To Date are required."))
	if filters.get("from_date") > filters.get("to_date"):
		frappe.throw(_("From Date cannot be after To Date."))

	rows = _aggregate(filters)
	_attach_short_leave(rows, filters)
	_attach_totals(rows, filters)
	return _columns(filters), rows, None, None, _summary(rows)


def _columns(filters):
	def duration(label, fieldname, width=130):
		return {"label": label, "fieldname": fieldname, "fieldtype": "Data", "width": width}

	columns = [
		{
			"label": _("Employee"),
			"fieldname": "employee",
			"fieldtype": "Link",
			"options": "Employee",
			"width": 130,
		},
		{"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 180},
		{
			"label": _("Department"),
			"fieldname": "department",
			"fieldtype": "Link",
			"options": "Department",
			"width": 150,
		},
		{"label": _("Net Adjustment"), "fieldname": "net_adjustment", "fieldtype": "HTML", "width": 150},
		duration(_("Late Coming"), "gross_late_display"),
		duration(_("Already Deducted"), "deducted_display"),
		duration(_("Late Outstanding"), "net_late_display", 150),
		duration(_("Early Going"), "early_out_display"),
		duration(_("Early Entry"), "early_entry_display"),
		duration(_("Late Exit"), "late_exit_display"),
	]

	applied = cint(filters.get("include_short_leave"))
	if applied:
		columns.append(duration(_("Short Leave Applied"), "short_leave_display", 150))

	# The same figure under two names: once it is in the net it is a balance,
	# and while it is not it is quota still owed to the employee.
	remaining_label = _("Short Leave Left") if applied else _("Pending Short Leave")
	columns += [
		{
			"label": remaining_label,
			"fieldname": "short_leave_remaining",
			"fieldtype": "Float",
			"precision": 2,
			"width": 130,
		},
		duration(f"{remaining_label} ({_('Hours')})", "short_leave_remaining_display", 170),
		{"label": _("Days"), "fieldname": "days", "fieldtype": "Float", "precision": 1, "width": 70},
		{"label": _("One Punch"), "fieldname": "inferred_days", "fieldtype": "Int", "width": 110},
		{"label": _("Skipped"), "fieldname": "skipped_days", "fieldtype": "Int", "width": 90},
		{
			"label": _("Company"),
			"fieldname": "company",
			"fieldtype": "Link",
			"options": "Company",
			"width": 140,
			"hidden": 1,
		},
	]
	return columns


def _attendance_rows(filters):
	"""The day rows in range, with the figures the Attendance save recorded."""
	att = frappe.qb.DocType("Attendance")
	emp = frappe.qb.DocType("Employee")

	query = (
		frappe.qb.from_(att)
		.left_join(emp)
		.on(emp.name == att.employee)
		.select(
			att.name,
			att.employee,
			att.employee_name,
			att.department,
			att.company,
			att.attendance_date,
			att.status,
			att.shift,
			att.in_time,
			att.out_time,
			att.custom_late_coming_minutes,
			att.custom_late_coming_raw_minutes,
			att.custom_early_out_minutes,
			att.custom_early_out_raw_minutes,
			att.custom_early_ot_minutes,
			att.custom_late_ot_minutes,
			att.custom_deduction_minutes,
			att.custom_deduction_report_only,
			att.custom_deduction_policy,
			att.custom_short_leave_hours,
			att.working_hours,
			att.leave_type,
		)
		.where(
			(att.docstatus == 1)
			& (att.attendance_date >= filters.from_date)
			& (att.attendance_date <= filters.to_date)
		)
	)

	# An Absent day carries no meaningful in/out pair to measure against a full
	# shift, matching how the deduction policy treats it -- except where it
	# holds a lone punch, which hrms marks Absent for want of hours worked and
	# which is exactly the row this report places by hand.
	#
	# A Half Day is kept for one figure only: the hours worked past the half
	# day's own minimum, which the day never credits. Its late and early
	# figures stay out, as before.
	query = query.where((att.status != "Absent") | (att.in_time.isnotnull() & att.out_time.isnull()))

	for field, column in (
		("company", att.company),
		("employee", att.employee),
		("department", att.department),
		("shift", att.shift),
	):
		if filters.get(field):
			query = query.where(column == filters.get(field))
	if filters.get("branch"):
		query = query.where(emp.branch == filters.get("branch"))

	# The desk filters the rows it shows by the viewer's User Permissions, but
	# it cannot reach the totals a script report works out for itself. Applying
	# them here keeps the figures and the table describing the same people --
	# otherwise someone restricted to their own record is told that 21
	# employees owe three days, and shown one row owing nothing.
	for link_doctype, column in (("Employee", att.employee), ("Company", att.company)):
		allowed = _permitted_values(link_doctype)
		if allowed:
			query = query.where(column.isin(allowed))

	return query.run(as_dict=True)


def _permitted_values(link_doctype):
	"""The values of `link_doctype` this session may see on an Attendance.

	Empty means unrestricted, which is what Administrator and anyone without a
	User Permission on that doctype get.
	"""
	from frappe.permissions import get_user_permissions

	rows = (get_user_permissions(frappe.session.user) or {}).get(link_doctype) or []
	# A permission may be pinned to particular doctypes; one that is pinned
	# elsewhere does not narrow this report.
	return [
		row.get("doc")
		for row in rows
		if row.get("doc") and row.get("applicable_for") in (None, "", "Attendance")
	]


def _punch_counts(names):
	"""{attendance: number of linked Employee Checkins}, one query."""
	if not names:
		return {}
	checkin = frappe.qb.DocType("Employee Checkin")
	from frappe.query_builder.functions import Count

	rows = (
		frappe.qb.from_(checkin)
		.select(checkin.attendance, Count(checkin.name).as_("punches"))
		.where(checkin.attendance.isin(list(names)))
		.groupby(checkin.attendance)
	).run(as_dict=True)
	return {row.attendance: cint(row.punches) for row in rows}


def _is_single_punch(row, punches):
	"""True when the day rests on one punch.

	Three signatures, because the link between Checkin and Attendance is not
	always written: exactly one linked checkin, an arrival with no departure,
	or an arrival and departure at the same instant.
	"""
	if punches.get(row.name) == 1:
		return True
	if row.in_time and not row.out_time:
		return True
	return bool(row.in_time) and row.in_time == row.out_time


def _shift_clocks(names):
	"""{shift: clock} for the shifts in play: start, end, both graces, and the
	hours a half day has to reach before it is marked Absent instead."""
	names = [name for name in dict.fromkeys(names) if name]
	if not names:
		return {}
	shift = frappe.qb.DocType("Shift Type")
	rows = (
		frappe.qb.from_(shift)
		.select(
			shift.name,
			shift.start_time,
			shift.end_time,
			shift.enable_late_entry_marking,
			shift.late_entry_grace_period,
			shift.enable_early_exit_marking,
			shift.early_exit_grace_period,
			shift.working_hours_threshold_for_absent,
			shift.custom_lunch_start,
			shift.custom_lunch_end,
		)
		.where(shift.name.isin(names))
	).run(as_dict=True)
	return {row.name: row for row in rows}


def _shift_window(row, clock):
	"""start, end of this row's shift, or None when the shift says nothing."""
	if not clock or clock.start_time is None or clock.end_time is None:
		return None

	date = getdate(row.attendance_date)
	start = get_datetime(date) + clock.start_time
	end = get_datetime(date) + clock.end_time
	# A shift that ends before it starts runs past midnight.
	if end <= start:
		end += timedelta(days=1)
	return start, end


def _is_lunch_punch(row, clock):
	"""Whether this day's `in_time` landed inside the shift's lunch window.

	A punch taken over lunch says nothing about when the day began: it is what
	the device kept when the morning punch was missed, and reading it as an
	arrival charges hours nobody was late by. The day itself still counts; only
	its late coming and early going are dropped. Time already at work -- early
	entry and late exit -- is untouched.

	An Absent day is left alone: there is no attendance there to correct.
	"""
	if not clock or not row.in_time or row.status == "Absent":
		return False
	start, end = clock.custom_lunch_start, clock.custom_lunch_end
	if start is None or end is None or end <= start:
		return False
	punch = get_datetime(row.in_time)
	moment = timedelta(hours=punch.hour, minutes=punch.minute, seconds=punch.second)
	return start <= moment <= end


def _short_leave_windows(days):
	"""{(employee, date): [(from, to)]} for the submitted short leaves in range.

	One query for the whole report, not one per day: a month of a hundred
	employees would otherwise be a hundred round trips.
	"""
	employees = {row.employee for row in days if row.employee}
	dates = [row.attendance_date for row in days if row.attendance_date]
	if not employees or not dates:
		return {}

	request = frappe.qb.DocType("Short Leave Request")
	rows = (
		frappe.qb.from_(request)
		.select(request.employee, request.date, request.from_time, request.to_time)
		.where(
			(request.docstatus == 1)
			& request.employee.isin(list(employees))
			& request.date.between(min(dates), max(dates))
		)
	).run(as_dict=True)

	windows = {}
	for row in rows:
		if row.from_time is None or row.to_time is None:
			continue
		windows.setdefault((row.employee, getdate(row.date)), []).append((row.from_time, row.to_time))
	return windows


def _worked_through_short_leave(row, clock, windows):
	"""Minutes worked inside time the employee was excused from.

	A short leave from 17:00 to 18:30 says the employee may go at 17:00. Leaving
	at 17:30 is half an hour given back that nothing else records: the day's own
	figures measure against the shift, and against the shift that half hour is
	simply time before the end. It is counted as Late Exit, the same reading a
	Half Day's uncredited hours get -- time at work beyond what the day asks for.

	Bounded by the shift's end so it can never overlap Late Exit proper, which
	starts there. Both ends of the day are covered: a morning short leave the
	employee came back early from counts the same way.
	"""
	day = windows.get((row.employee, getdate(row.attendance_date)))
	if not day or not row.in_time or not row.out_time:
		return 0

	punch_in = get_datetime(row.in_time)
	punch_out = get_datetime(row.out_time)
	midnight = get_datetime(getdate(row.attendance_date))
	shift_end = (_shift_window(row, clock) or (None, None))[1]

	worked = 0
	for start, end in day:
		window_start = midnight + start
		window_end = midnight + end
		if shift_end and window_end > shift_end:
			window_end = shift_end
		overlap = min(punch_out, window_end) - max(punch_in, window_start)
		worked += max(round(overlap.total_seconds() / 60.0), 0)
	return worked


def _was_judged(row):
	"""Whether anything measured this day's lateness already.

	A policy name, or a figure of its own, means it did. All of them empty
	means nobody looked: no policy matched, the policy is disabled, or none
	exists. A zero there is not "on time", it is "never measured", and the
	punches are read instead.

	Short leave hours count as judged too: an approved absence already took
	those minutes off, and measuring the punches again would charge for them.
	"""
	return bool(
		row.custom_deduction_policy
		or cint(row.custom_late_coming_minutes)
		or cint(row.custom_late_coming_raw_minutes)
		or cint(row.custom_early_out_minutes)
		or cint(row.custom_early_out_raw_minutes)
		or flt(row.custom_short_leave_hours)
	)


def _measure_punches(row, clock, grace):
	"""The day's four figures read straight off the punches.

	Returns (late, early_out, early_entry, late_exit). Used for a day nothing
	measured: the stored figures are zero there, and a zero would read as "on
	time". How late somebody came, and how long they stayed, are facts of the
	clock, not of whether anybody chose to deduct or to pay for them.
	"""
	window = _shift_window(row, clock)
	if not window or not row.in_time or not row.out_time:
		return 0, 0, 0, 0

	start, end = window
	punch_in = get_datetime(row.in_time)
	punch_out = get_datetime(row.out_time)

	def minutes(delta):
		return max(round(delta.total_seconds() / 60.0), 0)

	late_allowance = (
		cint(clock.late_entry_grace_period) if (grace and cint(clock.enable_late_entry_marking)) else 0
	)
	early_allowance = (
		cint(clock.early_exit_grace_period) if (grace and cint(clock.enable_early_exit_marking)) else 0
	)
	late = max(minutes(punch_in - start) - late_allowance, 0)
	early_out = max(minutes(end - punch_out) - early_allowance, 0)
	# The other side of each: in before the shift opened, out after it closed.
	# No grace comes off these -- grace forgives being late, it does not shorten
	# time already worked.
	return late, early_out, minutes(start - punch_in), minutes(punch_out - end)


def _place_single_punch(row, clock, grace):
	"""Read the lone punch as an arrival or a departure, by which end it is near.

	Returns (late, early_out, early_entry, late_exit) in minutes. Only the half
	the punch speaks to is filled in; the other half of the day is unknown and
	is left at zero rather than invented.
	"""
	window = _shift_window(row, clock) if row.in_time else None
	if not window:
		return 0, 0, 0, 0

	start, end = window
	punch = get_datetime(row.in_time)

	def minutes(delta):
		return max(round(delta.total_seconds() / 60.0), 0)

	if abs(punch - start) <= abs(punch - end):
		# Nearer the start of the shift: an arrival.
		allowance = (
			cint(clock.late_entry_grace_period) if (grace and cint(clock.enable_late_entry_marking)) else 0
		)
		return max(minutes(punch - start) - allowance, 0), 0, minutes(start - punch), 0

	# Nearer the end: a departure.
	allowance = (
		cint(clock.early_exit_grace_period) if (grace and cint(clock.enable_early_exit_marking)) else 0
	)
	return 0, max(minutes(end - punch) - allowance, 0), 0, minutes(punch - end)


def _uncredited_minutes(row, clock):
	"""Minutes worked on a Half Day that the day never credited.

	A Half Day asks only for the shift's `working_hours_threshold_for_absent`
	-- below it the day is Absent instead. Everything above that line was
	worked and earns nothing extra: half a day is half a day whether it took
	3.5 hours or 7. That gap is real time at work, so it is counted as Late
	Exit -- time stayed beyond what the day credits -- and is the one figure a
	Half Day contributes here.

	Zero when the shift sets no such minimum, because then nothing says what
	the half day was owed.
	"""
	if not clock:
		return 0
	minimum = flt(clock.working_hours_threshold_for_absent)
	if minimum <= 0:
		return 0
	return max(round((flt(row.working_hours) - minimum) * 60.0), 0)


def _aggregate(filters):
	"""Day rows folded into one row per employee."""
	days = _attendance_rows(filters)
	if not days:
		return []

	punches = _punch_counts([row.name for row in days])
	clocks = _shift_clocks([row.shift for row in days])
	short_leaves = _short_leave_windows(days)
	grace = cint(filters.get("consider_grace_period"))
	include_short_leave = cint(filters.get("include_short_leave"))

	totals = {}
	for row in days:
		bucket = totals.get(row.employee)
		if bucket is None:
			bucket = totals[row.employee] = frappe._dict(
				employee=row.employee,
				employee_name=row.employee_name,
				department=row.department,
				company=row.company,
				gross_late=0,
				deducted=0,
				early_out=0,
				early_entry=0,
				late_exit=0,
				short_leave_minutes=0,
				days=0,
				skipped_days=0,
				inferred_days=0,
				half_days=0,
				lunch_days=0,
			)

		if _is_single_punch(row, punches):
			# Nothing was measured on this day, so the stored figures are all
			# zero. The punch itself is the only evidence; place it.
			clock = clocks.get(row.shift)
			if not (clock and row.in_time and clock.start_time is not None):
				# No shift to measure the punch against, so it says nothing at
				# all. Not the same as a punch that landed exactly on time.
				bucket.skipped_days += 1
				continue
			late, early_out, early_entry, late_exit = _place_single_punch(row, clock, grace)
			if _is_lunch_punch(row, clock):
				late = early_out = 0
				bucket.lunch_days += 1
			bucket.inferred_days += 1
			bucket.gross_late += late
			bucket.early_out += early_out
			bucket.early_entry += early_entry
			bucket.late_exit += late_exit
			continue

		if row.status == "Half Day":
			# Counted for the uncredited time alone. Its late and early figures
			# are left out, as they were when the row was excluded outright, so
			# no existing column moves because of this.
			#
			# A Half Day backed by a leave is half a day by arrangement, not for
			# want of hours, so there is nothing uncredited about it.
			if not row.leave_type:
				bucket.half_days += 1
				# Time worked past what the half day asked for is time stayed
				# beyond what the day counts, which is Late Exit.
				bucket.late_exit += _uncredited_minutes(row, clocks.get(row.shift))
			continue

		bucket.days += 1
		late, early_out, early_entry, late_exit = _measure_punches(row, clocks.get(row.shift), grace)

		if _is_lunch_punch(row, clocks.get(row.shift)):
			# The day stays, its lateness does not: the punch that would have
			# measured it is a lunch punch.
			bucket.lunch_days += 1
		elif _was_judged(row):
			# Grace off means the figures before the grace period was applied.
			bucket.gross_late += cint(
				row.custom_late_coming_minutes if grace else row.custom_late_coming_raw_minutes
			)
			bucket.early_out += cint(
				row.custom_early_out_minutes if grace else row.custom_early_out_raw_minutes
			)
		else:
			bucket.gross_late += late
			bucket.early_out += early_out

		# Early Entry and Late Exit are the overtime pass's figures, which only
		# exist where overtime is configured. Where it recorded nothing, the
		# punches still say when the employee arrived and left.
		stored_early_entry = cint(row.custom_early_ot_minutes)
		stored_late_exit = cint(row.custom_late_ot_minutes)
		bucket.early_entry += stored_early_entry or early_entry
		bucket.late_exit += stored_late_exit or late_exit
		# Time worked inside an approved short leave: hours given back that the
		# shift clock alone cannot see.
		bucket.late_exit += _worked_through_short_leave(row, clocks.get(row.shift), short_leaves)
		# Report Only records what it would have taken but takes nothing, so it
		# must not be shown as settled.
		if not cint(row.custom_deduction_report_only):
			bucket.deducted += cint(row.custom_deduction_minutes)
		if include_short_leave:
			bucket.short_leave_minutes += flt(row.custom_short_leave_hours) * 60.0

	for bucket in totals.values():
		# A half day is half a day present: 12 full days and one half day is
		# 12.5, which is the figure payroll and the employee both expect.
		bucket.days = flt(bucket.days) + 0.5 * bucket.half_days

	return sorted(totals.values(), key=lambda r: (r.employee_name or "", r.employee))


def _attach_short_leave(rows, filters):
	"""The quota left at the end of the range, shown and never spent here.

	Deliberately not applied to the lateness figures: an unused quota is not a
	payment, and forgiving lateness with it would hide both the lateness and
	the quota in one move. HR decides.
	"""
	if not rows:
		return
	balances = bulk_balance([row.employee for row in rows], filters.to_date)
	for row in rows:
		balance = balances.get(row.employee)
		row.short_leave_remaining = flt(balance.remaining, 2) if balance else 0.0
		# Rounded to the minute: remaining * hours_per_short_leave is a float,
		# and the stray seconds it leaves read as false precision on a quota
		# nobody counts in seconds.
		row.short_leave_remaining_minutes = round(flt(balance.remaining_hours) * 60.0) if balance else 0
		row.short_leave_period_end = balance.period_end if balance else None


def _attach_totals(rows, filters):
	"""Net figures and the display strings, once per row."""
	include_short_leave = cint(filters.get("include_short_leave"))

	for row in rows:
		row.net_late = max(row.gross_late - row.deducted, 0)

		# Time given back, less time owed.
		#
		# Only the UNUSED quota counts. The hours a short leave already paid
		# for are spent, not earned: the deduction took them out of gross_late
		# above, and a day an approved request excused never reached gross_late
		# at all. Adding short_leave_minutes here would credit the same relief
		# a second time. The column stays on the report because HR wants to see
		# what the quota was spent on; it is not part of the net.
		net = (
			row.early_entry
			+ row.late_exit
			+ (row.short_leave_remaining_minutes if include_short_leave else 0)
			- row.net_late
			- row.early_out
		)

		row.gross_late_display = _duration(row.gross_late)
		row.deducted_display = _duration(row.deducted)
		row.net_late_display = _duration(row.net_late)
		row.early_out_display = _duration(row.early_out)
		row.early_entry_display = _duration(row.early_entry)
		row.late_exit_display = _duration(row.late_exit)
		row.short_leave_display = _duration(row.short_leave_minutes)
		row.short_leave_remaining_display = _duration(row.short_leave_remaining_minutes)
		row.net_adjustment_minutes = net
		row.net_adjustment = _signed(net)


def _duration(minutes):
	"""Minutes as the same duration string the rest of the desk uses.

	format_duration answers "" for zero, which in a table reads as a figure
	that was never worked out rather than one that came to nothing.
	"""
	seconds = round(flt(minutes) * 60)
	return format_duration(seconds) if seconds else "0m"


def _signed(minutes):
	colour = "green" if minutes > 0 else "red" if minutes < 0 else "inherit"
	sign = "+" if minutes > 0 else "-" if minutes < 0 else ""
	return f"<span style='color:{colour}'>{sign}{_duration(abs(minutes))}</span>"


def _summary(rows):
	owed = sum(row.net_late for row in rows)
	settled = sum(row.deducted for row in rows)
	skipped = sum(row.skipped_days for row in rows)
	lunch = sum(row.lunch_days for row in rows)

	summary = [
		{"label": _("Employees"), "value": len(rows), "datatype": "Int"},
		{
			"label": _("Late Outstanding"),
			"value": _duration(owed),
			"datatype": "Data",
			"indicator": "Red" if owed else "Green",
		},
		{
			"label": _("Already Deducted"),
			"value": _duration(settled),
			"datatype": "Data",
			"indicator": "Blue",
		},
	]
	if skipped:
		# Not a footnote: every skipped day is an Attendance row somebody has
		# to repair, and it is invisible in the table by design.
		summary.append(
			{
				"label": _("Days Skipped ({0})").format(UNPLACEABLE),
				"value": skipped,
				"datatype": "Int",
				"indicator": "Orange",
			}
		)
	if lunch:
		# The same reason: the day is counted, its lateness is not, and the
		# table alone would not say why.
		summary.append(
			{
				"label": _("Days Not Charged (first punch taken over lunch)"),
				"value": lunch,
				"datatype": "Int",
				"indicator": "Orange",
			}
		)
	return summary
