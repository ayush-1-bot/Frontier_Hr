"""What an approved short leave does to the day's Attendance.

Three things, each a policy switch:

  excuse_late_and_early      the minutes the short leave covers are not counted
                             as late coming or early going, so the day is not
                             deducted for time the employee had permission to
                             miss
  mark_present_when_covered  the approved hours count toward the shift's
                             working hours thresholds, so the day's status is
                             not left short either
  paid                       those hours are added back to the payable day, so
                             the employee is paid for them

Without the first, an approved short leave would be punished exactly like an
unapproved lateness -- the employee would spend a short leave AND lose pay for
the same two hours.
"""

from datetime import datetime

import frappe
from frappe.utils import cint, flt, get_time, getdate

from frontier_hr.overtime_extension.overrides.attendance import _resolve_shift_name, _worked_hours
from frontier_hr.short_leave.api import approved_requests, resolve_policy


def _overlap_minutes(start, end, window_start, window_end):
	"""Minutes two windows share. Zero when either is empty or they miss."""
	if not (start and end and window_start and window_end):
		return 0.0
	first = max(start, window_start)
	last = min(end, window_end)
	return max((last - first).total_seconds() / 60.0, 0.0)


def _policy_for(doc):
	if not doc.get("employee"):
		return None
	return resolve_policy(doc.employee, doc.get("attendance_date"), shift=doc.get("shift"))


def excused_split(doc, shift_start, shift_end, in_time, out_time):
	"""Minutes of late coming and early going an approved short leave covers.

	Takes the shift window already worked out by the caller rather than
	recomputing it: the deduction pass owns that calculation, night shifts
	included, and two copies of it would drift.
	"""
	policy = _policy_for(doc)
	if not policy or not cint(policy.excuse_late_and_early):
		return 0.0, 0.0

	late = early = 0.0
	date = getdate(doc.attendance_date)
	for row in approved_requests(doc.employee, date):
		start = datetime.combine(date, get_time(row.from_time))
		end = datetime.combine(date, get_time(row.to_time))
		# The late window is shift start up to arrival; the early window is
		# departure up to shift end. A short leave in the middle of the day
		# overlaps neither, and excuses nothing -- correctly, since the
		# employee was neither late nor gone early.
		late += _overlap_minutes(start, end, shift_start, in_time)
		early += _overlap_minutes(start, end, out_time, shift_end)

	return late, early


# What the deduction writes in the Attendance breakup when it spends short
# leave by itself. Kept in step with deduction_policy.overrides.attendance.
DEDUCTION_SOURCE = "Short Leave"


def _approved_hours(doc):
	"""Hours of approved short leave on this day."""
	if not doc.get("employee") or not doc.get("attendance_date"):
		return 0.0
	return flt(sum(flt(row.hours) for row in approved_requests(doc.employee, doc.attendance_date)), 3)


def _auto_taken_hours(doc):
	"""Hours the deduction spent out of the quota without a request.

	A deduction policy that deducts from Short Leave charges the day's
	lateness straight to the quota, so the employee pays for the missing time
	with short leave whether or not they thought to apply for it. That is the
	same bargain an approved request strikes, and it has to count the same way
	here -- otherwise applying keeps the day Present and forgetting to apply
	costs half a day, for identical hours and an identical charge.

	Read from the breakup on the document, not from the database: on a save
	this pass runs straight after the deduction wrote those rows.
	"""
	return flt(
		sum(
			flt(row.hours)
			for row in doc.get("custom_deduction_breakup") or []
			if row.source == DEDUCTION_SOURCE
		),
		3,
	)


def promote_status(doc, method=None):
	"""Count approved short leave toward the day's status.

	hrms decides Present / Half Day / Absent from working hours alone, in
	`ShiftType.get_attendance`, before anyone has looked at whether the missing
	hours were approved. An employee who came in at 9:30 on an approved short
	leave and left on time is therefore marked Half Day -- or Absent -- for time
	they had permission to miss, and nothing downstream puts it right.

	So the same two thresholds are applied again here, to the hours worked PLUS
	the hours approved. The rungs are hrms's own, in hrms's order, which is why
	a day can also climb out of Absent into Half Day.

	Runs twice in the save chain, and is written to be run any number of times:
	it only ever raises a status, never lowers one.

	  before `credit_paid_hours`  which skips an Absent day, so a day promoted
	                              by an approved request is then paid like any
	                              other
	  after  `apply_deduction`    which is when the quota the deduction spent
	                              by itself is known at all. It only ever
	                              spends on a day it processes, and it skips
	                              Absent days, so this pass can only find a
	                              Half Day -- one whose hours were already
	                              credited by the pass before it.

	Only the status is touched; the hours belong to `credit_paid_hours`.
	"""
	if doc.get("status") not in ("Half Day", "Absent"):
		return

	# A Half Day that came from a leave is not an hours shortfall. It is already
	# accounted for, and payroll reads the pair of fields together.
	if doc.get("leave_type") or doc.get("leave_application"):
		return

	policy = _policy_for(doc)
	if not policy or not cint(policy.mark_present_when_covered):
		return

	hours = _approved_hours(doc) + _auto_taken_hours(doc)
	if not hours:
		return

	shift = _resolve_shift_name(doc)
	if not shift:
		return

	absent_below, half_day_below = frappe.get_cached_value(
		"Shift Type",
		shift,
		["working_hours_threshold_for_absent", "working_hours_threshold_for_half_day"],
	)
	covered = _worked_hours(doc) + hours

	# A hair of tolerance: 7.75 worked as 7.749999 must not cost the whole day.
	if flt(half_day_below) and covered >= flt(half_day_below) - 0.0001:
		doc.status = "Present"
		# Only meaningful on a Half Day, and hrms hides it elsewhere; left
		# behind it would show up in exports as a half day that is not one.
		doc.half_day_status = None
	elif doc.status == "Absent" and flt(absent_below) and covered >= flt(absent_below) - 0.0001:
		doc.status = "Half Day"
		# What hrms itself writes for a half day with no leave record behind it.
		doc.half_day_status = "Absent"


def credit_paid_hours(doc, method=None):
	"""Add paid short leave hours back to the day's payable hours.

	Runs between the overtime pass, which rebuilds custom_base_hours from the
	punches, and the deduction pass, which subtracts from it -- so the hours
	are there to be paid and still available for a deduction to take if the
	employee was late beyond what the short leave covers.

	Idempotent because the rebuild happens on every save.
	"""
	doc.custom_short_leave_hours = 0

	if doc.get("status") in ("Absent", "On Leave"):
		return

	policy = _policy_for(doc)
	if not policy:
		return

	hours = flt(sum(flt(row.hours) for row in approved_requests(doc.employee, doc.attendance_date)), 3)
	if not hours:
		return

	doc.custom_short_leave_hours = hours
	if not cint(policy.paid):
		return

	payable = flt(doc.get("custom_base_hours")) + hours
	standard = flt(doc.get("standard_working_hours"))
	# Never pay more than a full day: the short leave replaces hours that were
	# missed, it does not add to a day that was already complete.
	doc.custom_base_hours = min(payable, standard) if standard else payable
