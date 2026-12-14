"""
Late Coming and Early Out deduction
-----------------------------------
All behaviour comes from a `Late Coming and Early Out Deduction Policy` record;
nothing is decided here.

Runs on every Attendance save/submit, after apply_buffer_logic, whose
custom_base_hours it subtracts from.

  1. RESOLVE  the policy for this employee/day.
  2. MEASURE  minutes late/early against the shift, less the grace.
  3. SLAB     look the minutes up in the Deduction Range table.
  4. WALK     the Deduction Priority table, top to bottom.

Leave is only reserved on save; it reaches the ledger on submit and comes back
on cancel.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, get_first_day, get_last_day, getdate

from frontier_hr.overtime_extension.overrides.attendance import (
	_get_shift_settings,
	apply_buffer_logic,
)

# No punch pair to judge. Half Day has one and can be late, so it is excluded.
NO_PUNCH_STATUSES = ("Absent", "On Leave")

POLICY_DOCTYPE = "Late Coming and Early Out Deduction Policy"

# Deduct the minutes actually lost, rather than the Deduction Range figure.
ACTUAL_MINUTES = "Actual Late Minutes"

# Deduct From option that spends the employee's short leave quota.
SHORT_LEAVE = "Short Leave"

# Scope filters, most specific first; also the tie-break weight.
SCOPE_FIELDS = ("employee_grade", "shift_type", "department", "branch")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def apply_deduction(doc, method=None):
	_clear_fields(doc)

	if doc.get("status") in NO_PUNCH_STATUSES:
		return

	shift = _get_shift_settings(doc)
	if not shift or not shift.get("start_time") or not shift.get("end_time"):
		return

	policy = _resolve_policy(doc, shift)
	if not policy:
		return

	doc.custom_deduction_policy = policy.name

	# Grace is a quota, not a daily tolerance — see _grace_for.
	late_raw = _late_minutes(doc, shift, policy, grace=0)
	early_raw = _early_minutes(doc, shift, policy, grace=0)

	# An approved Short Leave Request is permission to miss those minutes, so
	# they are taken off BEFORE the grace and the ranges are applied. Charging
	# them would punish an approved absence exactly like an unapproved one, and
	# the employee would pay for it twice -- once in quota, once in pay.
	late_raw, early_raw = _less_short_leave(doc, shift, late_raw, early_raw)

	doc.custom_late_coming_raw_minutes = late_raw
	doc.custom_early_out_raw_minutes = early_raw

	late = max(late_raw - _grace_for(doc, shift, policy, "late", late_raw), 0)
	early = max(early_raw - _grace_for(doc, shift, policy, "early", early_raw), 0)
	doc.custom_late_coming_minutes = late
	doc.custom_early_out_minutes = early
	if not (late or early):
		return

	if policy.deduction_basis == ACTUAL_MINUTES:
		# Deduct exactly what was lost, no rounding up to a range.
		minutes = late + early
	else:
		minutes = _slab_minutes(policy, "Late Coming", late) if late else 0
		minutes += _slab_minutes(policy, "Early Out", early) if early else 0

	doc.custom_deduction_report_only = cint(policy.report_only)
	# What the ranges ask for is not always what the sources can cover: a quota
	# runs out mid-month and the rest of the lateness has nowhere to come from.
	# Only what was actually taken is recorded, so this field and the breakup
	# beside it can never disagree -- whichever of the two payroll reads, the
	# employee is charged for what was really deducted and nothing more.
	doc.custom_deduction_minutes = _walk_priority(doc, policy, minutes) if minutes else 0


def _posted_leaves(attendance, leave_type):
	"""Net leaves this Attendance has moved. Negative = debited, 0 = none/reversed."""
	total = frappe.db.sql(
		"""
		SELECT SUM(leaves) FROM `tabLeave Ledger Entry`
		WHERE docstatus = 1
		  AND transaction_type = 'Attendance'
		  AND transaction_name = %(name)s
		  AND leave_type = %(leave_type)s
		""",
		{"name": attendance, "leave_type": leave_type},
	)[0][0]
	return flt(total)


def _write_ledger(doc, leave_type, leaves):
	frappe.get_doc(
		{
			"doctype": "Leave Ledger Entry",
			"employee": doc.employee,
			"employee_name": doc.get("employee_name"),
			"leave_type": leave_type,
			"transaction_type": "Attendance",
			"transaction_name": doc.name,
			"leaves": leaves,
			"from_date": doc.attendance_date,
			"to_date": doc.attendance_date,
			"is_lwp": 0,
			"company": doc.company,
		}
	).insert(ignore_permissions=True).submit()


def post_leave_ledger(doc, method=None):
	"""Debit the reserved leave.

	Posts the difference between what is owed and what this row already moved,
	so a re-submit after a cancel debits again but a repeat submit does nothing.
	"""
	if cint(doc.get("custom_deduction_report_only")):
		return

	for row in doc.get("custom_deduction_breakup") or []:
		if row.source != "Leave" or not flt(row.leave_days):
			continue

		outstanding = -flt(row.leave_days) - _posted_leaves(doc.name, row.leave_type)
		if abs(outstanding) < 0.0001:
			continue
		_write_ledger(doc, row.leave_type, outstanding)


def resync_attendance_range(doc, method=None):
	"""Recompute the deduction on every Attendance day a leave or attendance
	request touched.

	hrms rewrites a SUBMITTED Attendance behind the ORM in three places, none
	of which run a hook, so the deduction and its leave debit never hear about
	it:

	  AttendanceRequest.create_or_update_attendance
	      db_set("status", ...)            Half Day -> Present
	  LeaveApplication.create_or_update_attendance
	      db_set("status", ...)            Half Day / Absent -> On Leave
	  LeaveApplication.cancel_attendance
	      set_value("docstatus", 2)        a cancel that fires no on_cancel

	The second one leaves the employee short a leave they were never late for:
	an approved leave turns the day into On Leave, which has no punches to be
	late from, but the Leave Ledger Entry the deduction posted stays behind.
	The third leaves that entry behind on a row that no longer exists.

	Both doctypes carry employee / from_date / to_date, so one pass serves
	both. The whole pipeline is re-run rather than patched, and the ledger is
	deleted before it is reposted, so running this twice changes nothing.
	"""
	if not (doc.get("employee") and doc.get("from_date") and doc.get("to_date")):
		return

	rows = frappe.get_all(
		"Attendance",
		filters={
			"employee": doc.employee,
			"attendance_date": ["between", [doc.from_date, doc.to_date]],
		},
		fields=["name", "docstatus"],
	)

	for row in rows:
		attendance = frappe.get_doc("Attendance", row.name)
		if row.docstatus == 2:
			# Cancelled, possibly by that raw docstatus flip, so give the leave
			# back. A row cancelled the normal way has already been cleared,
			# and the DELETE is a no-op the second time.
			cancel_leave_ledger(attendance)
		elif row.docstatus == 1:
			_resync_submitted(attendance)


# Written back by hand rather than through doc.save(): these rows are
# submitted and the deduction fields are not allow_on_submit.
_RESYNC_FIELDS = (
	# Written by the short leave pass, which the chain below re-runs: the day's
	# status can change when an approved short leave covers the shortfall.
	"status",
	"half_day_status",
	"custom_short_leave_hours",
	"custom_deduction_policy",
	"custom_late_coming_raw_minutes",
	"custom_late_coming_minutes",
	"custom_early_out_raw_minutes",
	"custom_early_out_minutes",
	"custom_deduction_minutes",
	"custom_deduction_report_only",
	"custom_deducted_leave_days",
	"custom_deducted_hours",
	# apply_deduction subtracts from this, so it has to be written with them.
	"custom_base_hours",
)


def _resync_submitted(attendance):
	"""Re-run save-path deduction over one submitted row and write the result.

	Reposts the ledger from scratch instead of adjusting it: the row's own
	entries are deleted first, which is also what makes _leave_balance read
	the balance this day started from, so the recompute sees the same state a
	first save would.
	"""
	cancel_leave_ledger(attendance)

	# The same chain, in the same order, as the Attendance save hooks. The
	# buffer pass rebuilds custom_base_hours from the punches and the deduction
	# subtracts from it, so without the rebuild a second resync would subtract
	# twice -- and without the short leave pass between them the rebuild would
	# drop the hours an approved short leave paid for.
	from frontier_hr.short_leave.overrides.attendance import credit_paid_hours, promote_status

	apply_buffer_logic(attendance)
	promote_status(attendance)
	credit_paid_hours(attendance)
	apply_deduction(attendance)
	promote_status(attendance)

	frappe.db.set_value(
		"Attendance",
		attendance.name,
		{f: attendance.get(f) for f in _RESYNC_FIELDS},
		update_modified=False,
	)

	frappe.db.delete("Attendance Deduction Entry", {"parent": attendance.name})
	for idx, breakup in enumerate(attendance.get("custom_deduction_breakup") or [], 1):
		breakup.parent = attendance.name
		breakup.parenttype = "Attendance"
		breakup.parentfield = "custom_deduction_breakup"
		breakup.idx = idx
		breakup.db_insert()

	post_leave_ledger(attendance)


def recalculate_days(names):
	"""Resync submitted Attendance rows under the rule in force now.

	A day keeps the figures of the rule that judged it: changing the grace on
	the Shift Type, or a setting on the policy, never reaches rows already
	saved. Each row gets its own savepoint so one bad day does not throw the
	rest away.
	"""
	for name in names:
		attendance = frappe.get_doc("Attendance", name)
		if attendance.docstatus != 1:
			continue
		try:
			frappe.db.savepoint("recalculate_day")
			_resync_submitted(attendance)
		except Exception:
			frappe.db.rollback(save_point="recalculate_day")
			frappe.log_error(title=f"Deduction recalculate failed: {name}")


def cancel_leave_ledger(doc, method=None):
	"""Delete this row's ledger entries, as hrms does for a Leave Application.

	A Leave Ledger Entry cannot be cancelled, and a reversing entry cannot be
	inserted from on_cancel (the Attendance is already docstatus 2). Leaves the
	net at zero, so re-submitting debits again.
	"""
	frappe.db.sql(
		"""
		DELETE FROM `tabLeave Ledger Entry`
		WHERE transaction_type = 'Attendance' AND transaction_name = %s
		""",
		doc.name,
	)


# ---------------------------------------------------------------------------
# Policy resolution
# ---------------------------------------------------------------------------


def _resolve_policy(doc, shift):
	"""The enabled policy whose every set filter matches this row.

	Highest priority wins; ties go to the one pinning more scope fields, so a
	shift rule beats a company-wide one without HR numbering them.
	"""
	if not doc.get("company"):
		return None

	candidates = frappe.get_all(
		POLICY_DOCTYPE,
		filters={"enabled": 1, "company": doc.company},
		fields=["name", "priority", *list(SCOPE_FIELDS)],
	)
	if not candidates:
		return None

	# Attendance has department but not branch/grade.
	employee = frappe.db.get_value("Employee", doc.employee, ["branch", "grade"], as_dict=True) or {}
	actual = {
		"branch": employee.get("branch"),
		"department": doc.get("department"),
		"shift_type": shift.get("name"),
		"employee_grade": employee.get("grade"),
	}

	matches = []
	for row in candidates:
		if any(row.get(f) and row.get(f) != actual.get(f) for f in SCOPE_FIELDS):
			continue
		specificity = sum(1 for f in SCOPE_FIELDS if row.get(f))
		matches.append((cint(row.priority), specificity, row.name))

	if not matches:
		return None

	matches.sort(reverse=True)
	return frappe.get_cached_doc(POLICY_DOCTYPE, matches[0][2])


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


def _shift_window(doc, shift):
	"""Shift start and end as datetimes on this Attendance row's date."""
	work_date = getdate(doc.attendance_date)
	start = get_datetime(f"{work_date} {shift.start_time}")
	end = get_datetime(f"{work_date} {shift.end_time}")
	if end <= start:
		# Night shift: the row is dated to the day the shift starts.
		end += timedelta(days=1)
	return start, end


def _less_short_leave(doc, shift, late, early):
	"""Late and early minutes with any approved short leave taken off.

	Short leave is a module of its own and a site may not carry it, so its
	absence means there is simply nothing to excuse -- not a broken save on
	every Attendance row.
	"""
	if not (late or early):
		return late, early

	try:
		from frontier_hr.short_leave.overrides.attendance import excused_split
	except ImportError:
		return late, early

	start, end = _shift_window(doc, shift)
	excused_late, excused_early = excused_split(
		doc,
		start,
		end,
		get_datetime(doc.in_time) if doc.get("in_time") else None,
		get_datetime(doc.out_time) if doc.get("out_time") else None,
	)
	return max(late - int(excused_late), 0), max(early - int(excused_early), 0)


def _shift_grace(shift, kind):
	"""Grace minutes this shift allows, or 0 when its marking switch is off.

	The number lives on the Shift Type, beside the clock it forgives, so one
	shift cannot mean 10 minutes under one policy and 15 under another. The
	policy keeps only the count -- how many such days a period forgives, see
	_grace_for. The enable switch is honoured because that is what it means on
	the Shift Type in hrms: grace with marking off is not a tolerance, it is a
	number nobody asked to apply.
	"""
	if not shift:
		return 0
	if kind == "late":
		return cint(shift.late_entry_grace_period) if cint(shift.enable_late_entry_marking) else 0
	return cint(shift.early_exit_grace_period) if cint(shift.enable_early_exit_marking) else 0


def _late_minutes(doc, shift, policy, grace=None):
	if not doc.get("in_time"):
		return 0
	start, _end = _shift_window(doc, shift)
	late = (get_datetime(doc.in_time) - start).total_seconds() / 60.0
	if grace is None:
		grace = _shift_grace(shift, "late")
	return max(int(late - grace), 0)


def _early_minutes(doc, shift, policy, grace=None):
	if not doc.get("out_time"):
		return 0
	_start, end = _shift_window(doc, shift)
	early = (end - get_datetime(doc.out_time)).total_seconds() / 60.0
	if grace is None:
		grace = _shift_grace(shift, "early")
	return max(int(early - grace), 0)


# ---------------------------------------------------------------------------
# Allowed count
# ---------------------------------------------------------------------------


def _period_range(doc, policy):
	date = getdate(doc.attendance_date)

	if policy.allowance_period == "Weekly":
		# Sunday-Saturday, as overtime_extension.tasks uses.
		sunday = add_days(date, -((date.weekday() + 1) % 7))
		return sunday, add_days(sunday, 6)

	if policy.allowance_period == "Payroll Period":
		period = frappe.db.sql(
			"""
			SELECT start_date, end_date FROM `tabPayroll Period`
			WHERE company = %(company)s AND %(date)s BETWEEN start_date AND end_date
			LIMIT 1
			""",
			{"company": doc.company, "date": date},
			as_dict=True,
		)
		if period:
			return period[0].start_date, period[0].end_date
		# None covers the date: fall back to the month, not an unlimited quota.

	return get_first_day(date), get_last_day(date)


def _grace_for(doc, shift, policy, kind, raw_minutes):
	"""Grace this day gets: the full amount while allowed times remain, else 0 —
	which is what makes even one minute count once they run out.
	"""
	grace = _shift_grace(shift, kind)
	if not grace or raw_minutes <= 0:
		return grace

	if raw_minutes > grace:
		# Past the grace the whole lateness is charged, unless the policy says the
		# grace still comes off. Either way the day uses no allowed time up.
		return grace if cint(policy.apply_grace_beyond_limit) else 0

	allowed = cint(
		policy.allowed_late_count if (kind == "late" or policy.count_together) else policy.allowed_early_count
	)
	if allowed <= 0:
		return grace  # 0 = never runs out

	return grace if _grace_used(doc, policy, kind) < allowed else 0


def _grace_used(doc, policy, kind):
	"""Earlier days in the period the grace absorbed entirely — these use the
	quota up. Only days before this one, so the allowed times always go to the
	earliest occurrences whatever order HR saves rows in.
	"""
	start, end = _period_range(doc, policy)

	def clause(prefix):
		return f"(custom_{prefix}_raw_minutes > 0 AND custom_{prefix}_minutes = 0)"

	if policy.count_together:
		condition = f"({clause('late_coming')} OR {clause('early_out')})"
	else:
		condition = clause("late_coming" if kind == "late" else "early_out")

	used = frappe.db.sql(
		f"""
		SELECT COUNT(*) FROM `tabAttendance`
		WHERE employee = %(employee)s
		  AND docstatus < 2
		  AND name != %(name)s
		  AND attendance_date BETWEEN %(start)s AND %(end)s
		  AND attendance_date < %(date)s
		  AND {condition}
		""",
		{
			"employee": doc.employee,
			"name": doc.get("name") or "",
			"start": start,
			"end": end,
			"date": getdate(doc.attendance_date),
		},
	)[0][0]
	return cint(used)


# ---------------------------------------------------------------------------
# Deduction Range
# ---------------------------------------------------------------------------


def _slab_minutes(policy, scope, minutes):
	"""Minutes to deduct for this lateness. 0 when no range covers it, which is
	how HR switches a band off."""
	for row in policy.deduction_slabs:
		if row.applies_to not in (scope, "Both"):
			continue
		if minutes < cint(row.from_minutes):
			continue
		if row.to_minutes and minutes > cint(row.to_minutes):  # 0 = catch-all
			continue
		return cint(row.deduct_minutes)
	return 0


# ---------------------------------------------------------------------------
# Deduction Priority walk
# ---------------------------------------------------------------------------


def _walk_priority(doc, policy, minutes):
	"""Fill in the breakup: which source covers how much.

	Return the minutes actually covered, which is less than `minutes` when the
	sources run dry. The caller records that rather than what was asked for.

	Runs the same under Report Only, but nothing is actually taken —
	custom_base_hours is left alone and post_leave_ledger writes nothing.
	"""
	remaining = float(minutes)

	for row in policy.deduction_priority:
		# Sub-minute leftovers are float noise, not a real debt.
		if remaining < 1:
			break

		if row.source == "Working Hours":
			remaining = _take_from_working_hours(doc, remaining)
			continue

		if row.source == SHORT_LEAVE:
			remaining = _take_from_short_leave(doc, remaining)
			continue

		remaining = _take_from_leave(doc, row, remaining)

	doc.custom_deducted_leave_days = flt(
		sum(flt(r.leave_days) for r in doc.get("custom_deduction_breakup") or []), 3
	)

	# Sub-minute leftovers are float noise, not an uncovered debt.
	covered = minutes - remaining
	return round(covered) if covered >= 1 else 0


def _take_from_leave(doc, row, remaining):
	balance = _leave_balance(doc, row.leave_type)
	if balance <= 0:
		return remaining
	# Report Only never debits, so every day reads the same untouched balance:
	# a multi-day report shows what each day could take, not a running total.

	hours_per_unit, days_per_unit = flt(row.hours_per_unit), flt(row.days_per_unit)
	if hours_per_unit <= 0 or days_per_unit <= 0:
		# validate() rejects this; guard against a direct database edit.
		return remaining

	# Convert both ways through this row's own rate, so a partly covered
	# deduction hands the next row exactly what the balance missed.
	days_needed = remaining / 60.0 / hours_per_unit * days_per_unit
	days_taken = min(days_needed, balance)
	minutes_covered = days_taken / days_per_unit * hours_per_unit * 60.0

	doc.append(
		"custom_deduction_breakup",
		{
			"source": "Leave",
			"leave_type": row.leave_type,
			"minutes": round(minutes_covered),
			"leave_days": flt(days_taken, 3),
		},
	)
	return remaining - minutes_covered


def _take_from_short_leave(doc, remaining):
	"""Spend one of the employee's short leaves on the lateness.

	The employee never applied -- this is the deduction reaching into the quota
	on their behalf, so being late costs a short leave rather than leave
	balance or pay. A short leave they DID apply for has already been taken off
	the minutes by _less_short_leave, long before this row is reached, so the
	two can never charge for the same time.

	Nothing is written anywhere else: the breakup row is the record of what was
	spent, and short_leave.api.auto_consumed counts those rows back into the
	balance. That is what makes this idempotent -- the breakup is rebuilt from
	scratch on every save, and the rebuild reads a balance that excludes this
	row's own consumption.
	"""
	api = _short_leave_api()
	if not api:
		return remaining

	policy = api.resolve_policy(doc.employee, doc.attendance_date, shift=doc.get("shift"))
	if not policy:
		return remaining

	per_unit_minutes = flt(policy.hours_per_short_leave) * 60.0
	if per_unit_minutes <= 0:
		return remaining

	# Report Only reads the balance too, so a dry run reports what each day
	# could take -- it just never counts, because auto_consumed skips Report
	# Only rows. Same contract as the leave rows beside it.
	left = api.balance(doc.employee, doc.attendance_date, policy=policy, ignore_attendance=doc.name)
	if not left or left.remaining <= 0:
		return remaining

	if policy.consumption == api.WHOLE_UNIT:
		# One short leave per day, however little of it is needed -- the same
		# rule a request follows, so applying and being caught cost the same.
		units = 1.0
		minutes_covered = min(remaining, per_unit_minutes)
	else:
		minutes_covered = min(remaining, flt(left.remaining_hours) * 60.0)
		units = minutes_covered / per_unit_minutes

	if minutes_covered < 1:
		return remaining

	doc.append(
		"custom_deduction_breakup",
		{
			"source": SHORT_LEAVE,
			"minutes": round(minutes_covered),
			"hours": flt(minutes_covered / 60.0, 3),
			"units": flt(units, 3),
		},
	)
	return remaining - minutes_covered


def _short_leave_api():
	"""The short leave module, or None where it is not installed.

	A site can carry the deduction policy without short leave, and a policy
	row naming a module that is not there must take nothing rather than break
	every Attendance save.
	"""
	try:
		from frontier_hr.short_leave import api
	except ImportError:
		return None
	return api


def _take_from_working_hours(doc, remaining):
	"""Clears the remainder — nothing below it can take a shortfall.

	Reduces custom_base_hours only, never native working_hours. The overtime
	pass rebuilds custom_base_hours from the punches every save, so subtracting
	here is idempotent; working_hours is not rebuilt on every row and would
	compound. working_hours stays the measured day, custom_base_hours the
	payable one.

	Inert on a Present / Absent shift, where custom_base_hours is forced to 0 —
	use a leave row there instead.
	"""
	hours = remaining / 60.0

	if not cint(doc.get("custom_deduction_report_only")):
		doc.custom_base_hours = max(flt(doc.get("custom_base_hours")) - hours, 0.0)
	doc.custom_deducted_hours = flt(hours, 3)

	doc.append(
		"custom_deduction_breakup",
		{"source": "Working Hours", "minutes": round(remaining), "hours": flt(hours, 3)},
	)
	return 0.0


def _leave_balance(doc, leave_type):
	"""Balance left on the attendance date, straight off the ledger.

	Sums the whole allocation period up to and including this day, NOT just the
	rows whose own date range covers it. Our debits are single-day
	(from_date = to_date = the attendance date), so a "date BETWEEN from_date
	AND to_date" test matches none of the earlier ones and every day would read
	the full untouched allocation and debit it again.

	Not hrms's get_leave_balance_on: that runs a role check that would throw for
	non leave-approvers on every save. This row's own entries are excluded, so a
	re-save reads the balance it started from.
	"""
	date = getdate(doc.attendance_date)

	period = frappe.db.sql(
		"""
		SELECT MIN(from_date) AS start_date FROM `tabLeave Ledger Entry`
		WHERE docstatus = 1
		  AND employee = %(employee)s
		  AND leave_type = %(leave_type)s
		  AND is_expired = 0
		  AND transaction_type = 'Leave Allocation'
		  AND %(date)s BETWEEN from_date AND to_date
		""",
		{"employee": doc.employee, "leave_type": leave_type, "date": date},
		as_dict=True,
	)
	if not period or not period[0].start_date:
		return 0.0  # nothing allocated covers this day

	balance = frappe.db.sql(
		"""
		SELECT SUM(leaves) FROM `tabLeave Ledger Entry`
		WHERE docstatus = 1
		  AND employee = %(employee)s
		  AND leave_type = %(leave_type)s
		  AND is_expired = 0
		  AND from_date BETWEEN %(start_date)s AND %(date)s
		  AND NOT (transaction_type = 'Attendance' AND transaction_name = %(name)s)
		""",
		{
			"employee": doc.employee,
			"leave_type": leave_type,
			"start_date": period[0].start_date,
			"date": date,
			"name": doc.get("name") or "",
		},
	)[0][0]
	return max(flt(balance), 0.0)


# ---------------------------------------------------------------------------


def _clear_fields(doc):
	"""Recompute from scratch each save, so a policy edit or corrected punch
	leaves no stale deduction."""
	doc.custom_deduction_policy = None
	doc.custom_late_coming_raw_minutes = 0
	doc.custom_late_coming_minutes = 0
	doc.custom_early_out_raw_minutes = 0
	doc.custom_early_out_minutes = 0
	doc.custom_deduction_minutes = 0
	doc.custom_deduction_report_only = 0
	doc.custom_deducted_leave_days = 0
	doc.custom_deducted_hours = 0
	doc.custom_deduction_breakup = []
