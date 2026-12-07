"""
Attendance-driven leave accrual
-------------------------------
All behaviour comes from an `Attendance Leave Accrual Policy` record.

Each submitted Attendance adds its status's credit to a counter on the
Employee. A full day adds 1, a half day 0.5, whatever the policy's table says.
When the counter reaches the threshold (20 by default) the employee is granted
a leave and the threshold comes off the counter — 20.5 grants once and keeps
0.5.

The grant tops up the employee's Leave Allocation the way hrms's own earned
leave does, so it shows in every balance screen. Writing a ledger entry alone
would not: hrms reads the allocated side from `Leave Allocation` rows only.

A day inside the Leave Type's waiting period earns nothing. `applicable_after`
on the Leave Type is hrms's own waiting period, and hrms already blocks the
Leave Application until it passes, so earning before it would build a balance
the employee cannot touch.

Idempotent in both directions. `custom_accrual_credit_days` on the Attendance
records what that row contributed, so a re-save never credits twice and a
cancel takes back exactly what was given — including clawing back a grant if
the cancellation drops the counter back below the threshold.

`custom_accrual_counted` is the companion flag: ticked once a day has been
judged, even when it earns nothing. It carries no arithmetic — see
`_mark_counted` for why the credit float cannot answer "has this been counted?"
on its own. It is what the policy's Sync Counter button filters on.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, get_first_day, get_last_day, getdate

from frontier_hr.overtime_extension.overrides.attendance import _get_shift_settings
from frontier_hr.policy_scope import pinned_shifts

POLICY_DOCTYPE = "Attendance Leave Accrual Policy"
GRANT_LOG = "Attendance Leave Grant Log"

# Scope filters, most specific first; also the tie-break weight.
SCOPE_FIELDS = ("employee_grade", "shift_type", "department", "branch")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def accrue_on_submit(doc, method=None):
	policy = _resolve_policy(doc)
	if not policy:
		return

	credit = _credit_for(doc, policy)
	already = flt(doc.get("custom_accrual_credit_days"))
	if abs(credit - already) >= 0.0001:
		_apply_credit(doc, policy, credit - already)
		doc.db_set("custom_accrual_credit_days", credit, update_modified=False)

	_mark_counted(doc, 1)


def resync_attendance_range(doc, method=None):
	"""Re-credit every Attendance day a leave or attendance request touched.

	hrms changes a SUBMITTED Attendance behind the ORM in three places, none of
	which run a hook, so the accrual counter never hears about it:

	  AttendanceRequest.create_or_update_attendance
	      db_set("status", ...)            Half Day -> Present
	  LeaveApplication.create_or_update_attendance
	      db_set("status", ...)            Half Day / Absent -> On Leave
	  LeaveApplication.cancel_attendance
	      set_value("docstatus", 2)        a cancel that fires no on_cancel

	The last one is the worst: the row is cancelled in raw SQL, so
	reverse_on_cancel never runs and the day keeps credit it no longer earns.

	Both doctypes carry employee / from_date / to_date, so one pass serves
	both. Every branch is delta-based, so running this twice changes nothing.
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
			# Cancelled, possibly by that raw SQL flip. Give back whatever the
			# row still carries; reverse_on_cancel is a no-op at credit 0, so a
			# row cancelled through the normal path is not reversed twice.
			reverse_on_cancel(attendance)
		elif row.docstatus == 1:
			accrue_on_submit(attendance)


def reverse_on_cancel(doc, method=None):
	"""Take back exactly what this row gave, grants included."""
	credit = flt(doc.get("custom_accrual_credit_days"))
	if credit:
		policy = _resolve_policy(doc)
		if policy:
			_apply_credit(doc, policy, -credit)
		doc.db_set("custom_accrual_credit_days", 0, update_modified=False)

	# Untick whether or not the row carried credit: a day that earned nothing was
	# still judged, and a cancelled row must be judged again if it is ever
	# resubmitted or its status is rewritten behind the ORM.
	_mark_counted(doc, 0)


def _mark_counted(doc, counted):
	"""Record that the engine has judged this day - at any credit, zero included.

	Why a flag of its own, next to custom_accrual_credit_days: that float is 0
	both for a day never processed and for a day processed that earns nothing
	(Absent, LWP, a day inside the Leave Type's waiting period). Those two are
	not the same thing, and nothing could tell them apart, so every sync had to
	re-walk the entire history to find out. The float stays the credit arithmetic
	- the delta in accrue_on_submit is what makes a re-save safe - and this flag
	is only ever the "seen it" marker Sync Counter filters on.

	db_set, not self.field: the row is submitted, and the caller is a hook on a
	document that is already saved.
	"""
	if cint(doc.get("custom_accrual_counted")) == cint(counted):
		return
	if not doc.get("name"):
		# tasks.credit_non_working_days judges holidays through a synthetic
		# frappe._dict with no row behind it. Those days have no Attendance to
		# tick; their guard is the Employee watermark instead.
		return
	doc.db_set("custom_accrual_counted", cint(counted), update_modified=False)


# ---------------------------------------------------------------------------
# Counter
# ---------------------------------------------------------------------------


def _apply_credit(doc, policy, delta):
	"""Move the counter by `delta`, then settle any grants it crosses."""
	employee = frappe.get_doc("Employee", doc.employee)
	period = _period_key(doc, policy)
	stored = employee.get("custom_attendance_credit_period")

	counter = flt(employee.get("custom_attendance_credit_days"))

	# Only a LATER period resets the counter. A backfill walks older days after
	# newer ones are already stored, and treating that as a new period would
	# reset the counter and the earned total every time it stepped back.
	if stored and period > stored:
		counter = counter if policy.carry_forward_counter else 0.0
	period = max(period, stored) if stored else period

	counter += delta
	counter = _settle(doc, policy, employee, counter, period)

	employee.db_set("custom_attendance_credit_days", flt(counter, 3), update_modified=False)
	employee.db_set(
		"custom_attendance_leaves_earned",
		flt(_earned_in_period(employee.name, policy, period), 3),
		update_modified=False,
	)
	employee.db_set("custom_attendance_credit_period", period, update_modified=False)
	employee.db_set("custom_attendance_accrual_policy", policy.name, update_modified=False)


def _earned_in_period(employee, policy, period):
	"""Leaves already granted in this period, read back from the grant log.

	Derived rather than carried in a field: a field is wiped by any period
	change, and a wiped total silently disables both the per-period cap and the
	claw-back guard, leaving granted leave that nothing can take back.
	"""
	# Matched on the stored period, NOT on the month of grant_date. The counter
	# only ever moves forward, so a backfill crediting an older day charges the
	# grant to the newer period it is standing in -- and grant_date, which is
	# that older attendance date, then falls in the wrong month.
	# `period` was added later; rows without it fall back to the old rule.
	total = frappe.db.sql(
		"""
		SELECT SUM(leaves_granted) FROM `tabAttendance Leave Grant Log`
		WHERE employee = %(employee)s AND policy = %(policy)s {period_clause}
		""".format(
			period_clause=(
				"""AND (period = %(period)s
				        OR (COALESCE(period, '') = '' AND grant_date LIKE %(like)s))"""
				if policy.reset_period != "Never"
				else ""
			)
		),
		{"employee": employee, "policy": policy.name, "period": period, "like": f"{period}-%"},
	)[0][0]
	return flt(total)


def _settle(doc, policy, employee, counter, period):
	"""Grant while the counter is over the threshold; claw back while it is
	negative because a cancellation removed the days that earned a grant."""
	threshold = flt(policy.days_required)
	granted = flt(policy.leaves_granted)
	cap = flt(policy.max_leaves_per_period)

	while counter >= threshold:
		earned = _earned_in_period(employee.name, policy, period)
		if cap and earned + granted > cap + 0.0001:
			break  # the period's cap is reached; the counter simply keeps growing
		before = counter
		after = 0.0 if not policy.carry_forward_remainder else counter - threshold
		if not _grant(doc, policy, employee, granted, before, after, period):
			break  # allocation refused it; leave the counter alone to retry later
		counter = after

	while counter < 0:
		# Only give back what this policy actually granted in the period.
		if _earned_in_period(employee.name, policy, period) < granted - 0.0001:
			break
		before = counter
		after = counter + threshold
		if not _grant(doc, policy, employee, -granted, before, after, period):
			break
		counter = after

	return counter


def _period_key(doc, policy):
	"""Which reset period this Attendance falls in."""
	date = getdate(doc.attendance_date)
	if policy.reset_period == "Monthly":
		return date.strftime("%Y-%m")
	if policy.reset_period == "Yearly":
		return date.strftime("%Y")
	return "all"


# ---------------------------------------------------------------------------
# Granting
# ---------------------------------------------------------------------------


def _headroom(policy, employee, allocation):
	"""Leaves that may still be added before the Leave Type's own ceiling.

	`max_leaves_allowed` on the Leave Type is hrms's cap on what may be
	allocated in a leave period, and `allow_over_allocation` is its escape
	hatch. hrms enforces both in LeaveAllocation.validate_leave_allocation_days
	-- which a top-up never reaches, because it writes total_leaves_allocated
	with db_set. So the same question is asked here, over the same period and
	with hrms's own helper, rather than letting accrual walk past a limit HR
	set.

	None means no ceiling.
	"""
	ceiling, over_allocation = frappe.get_cached_value(
		"Leave Type", policy.leave_type, ["max_leaves_allowed", "allow_over_allocation"]
	)
	if not flt(ceiling) or cint(over_allocation):
		return None

	from hrms.hr.doctype.leave_allocation.leave_allocation import get_leave_allocation_for_period
	from hrms.hr.utils import get_leave_period

	start, end = getdate(allocation.from_date), getdate(allocation.to_date)
	# A Leave Period that contains the allocation is the window hrms measures
	# over; without one the allocation's own dates are the period.
	for row in get_leave_period(start, end, employee.company) or []:
		if getdate(row.from_date) <= start and end <= getdate(row.to_date):
			start, end = getdate(row.from_date), getdate(row.to_date)

	allocated = get_leave_allocation_for_period(
		employee.name, policy.leave_type, start, end, exclude_allocation=allocation.name
	)
	return flt(ceiling) - flt(allocated) - flt(allocation.total_leaves_allocated)


def _grant(doc, policy, employee, leaves, counter_before, counter_after, period):
	"""Returns True only when the leave actually reached an allocation, so a
	refusal leaves the counter untouched and the day can be retried."""
	date = getdate(doc.attendance_date)
	allocation = _find_allocation(employee.name, policy, date)

	if allocation:
		# Only a grant is capped. A claw-back takes back what was given and can
		# never push the allocation above a ceiling.
		headroom = _headroom(policy, employee, allocation) if flt(leaves) > 0 else None
		if headroom is not None and flt(leaves) > headroom + 0.0001:
			# Refused whole rather than part-granted: the counter arithmetic
			# assumes a full grant, and the days stay on the counter, so the
			# leave is granted if the ceiling is ever raised.
			frappe.logger().info(
				f"Attendance Leave Accrual: {employee.name} has reached the "
				f"{policy.leave_type} allocation ceiling; {flt(leaves)} day(s) "
				f"held on the counter"
			)
			return False
		_top_up(allocation, leaves, date)
	elif cint(policy.create_allocation_if_missing):
		# hrms refuses an allocation of zero, so a first grant has to create it
		# with the leaves already on it rather than topping up an empty one.
		# That first grant IS the allocation's opening balance.
		allocation = _create_allocation(employee.name, policy, date, leaves)
		if not allocation:
			return False
	else:
		# HR allocates by hand here. Returning False leaves the days on the
		# counter, so the leave is granted the moment an allocation covering
		# the day exists -- nothing is lost in the meantime.
		return False

	frappe.get_doc(
		{
			"doctype": GRANT_LOG,
			"employee": employee.name,
			"employee_name": employee.employee_name,
			"grant_date": doc.attendance_date,
			"period": period,
			"policy": policy.name,
			"leave_type": policy.leave_type,
			"leaves_granted": flt(leaves, 3),
			"counter_before": flt(counter_before, 3),
			"counter_after": flt(counter_after, 3),
			"triggered_by": doc.name,
			"leave_allocation": allocation.name,
			"reversed": 1 if leaves < 0 else 0,
		}
	).insert(ignore_permissions=True)
	return True


def _top_up(allocation, leaves, date):
	"""Add to an existing allocation exactly the way hrms's earned leave does:
	raise total_leaves_allocated, then write the matching ledger entry. hrms
	reads the allocated side from Leave Allocation rows, so a bare ledger entry
	would never reach a balance."""
	from hrms.hr.utils import create_additional_leave_ledger_entry

	allocation.db_set(
		"total_leaves_allocated",
		flt(allocation.total_leaves_allocated) + flt(leaves),
		update_modified=False,
	)
	create_additional_leave_ledger_entry(allocation, flt(leaves), date)


def _find_allocation(employee, policy, date):
	"""The submitted allocation covering the date, if any."""
	name = frappe.db.get_value(
		"Leave Allocation",
		{
			"employee": employee,
			"leave_type": policy.leave_type,
			"docstatus": 1,
			"from_date": ["<=", date],
			"to_date": [">=", date],
		},
		"name",
	)
	return frappe.get_doc("Leave Allocation", name) if name else None


def _create_allocation(employee, policy, date, leaves):
	"""Open the year's allocation with the first grant already on it."""
	if flt(leaves) <= 0:
		# Nothing to claw back from: the allocation that earned it is gone.
		return None

	try:
		return (
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": employee,
					"leave_type": policy.leave_type,
					"from_date": date.replace(month=1, day=1),
					"to_date": date.replace(month=12, day=31),
					"new_leaves_allocated": flt(leaves),
					"company": policy.company,
					"carry_forward": 0,
				}
			)
			.insert(ignore_permissions=True)
			.submit()
		)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Attendance Leave Accrual: allocation failed")
		return None


# ---------------------------------------------------------------------------
# Policy and credit
# ---------------------------------------------------------------------------


def _leave_is_paid(doc):
	"""True when the day's leave type is paid.

	No leave type means no leave, which is also not paid leave — the Half Day
	bonus below depends on that reading.
	"""
	leave_type = doc.get("leave_type")
	if not leave_type:
		return False
	return not cint(frappe.db.get_value("Leave Type", leave_type, "is_lwp"))


def _eligible_on(doc, policy):
	"""False while the day falls inside the Leave Type's waiting period.

	Read exactly the way hrms reads it in
	`LeaveApplication.validate_applicable_after` -- calendar days since Date of
	Joining -- so the first day an employee may apply is the first day they
	earn. Anything else would have them earning leave that hrms refuses to let
	them take.

	No leave type, no waiting period or no joining date on record: nothing to
	hold the day back, so it earns as before.
	"""
	if not policy.leave_type:
		return True

	waiting = cint(frappe.get_cached_value("Leave Type", policy.leave_type, "applicable_after"))
	if waiting <= 0:
		return True

	joining = frappe.get_cached_value("Employee", doc.employee, "date_of_joining")
	if not joining:
		return True

	return date_diff(getdate(doc.attendance_date), getdate(joining)) >= waiting


def _credit_for(doc, policy):
	"""Days this Attendance earns, from the policy's table."""
	# Inside the waiting period the day is simply worth nothing: the counter
	# does not move and no grant is made. Days there are not banked for later
	# -- the employee starts earning from the day they become eligible.
	if not _eligible_on(doc, policy):
		return 0.0

	# Work From Home has its own row in the credit table, so it needs no
	# switch of its own: set that row to 1 to rate it as a full present day.
	status = doc.get("status")

	# Leave Without Pay buys no leave: the employee was neither at work nor
	# being paid for the day, so it cannot count toward earning time off.
	unpaid = cint(policy.credit_paid_leave_only) and not _leave_is_paid(doc)
	if status == "On Leave" and unpaid:
		return 0.0

	for row in policy.credits:
		if row.attendance_status != status:
			continue
		if (
			status == "Half Day"
			and doc.get("half_day_status") == "Present"
			and flt(row.half_day_credit)
			and not unpaid
		):
			# The other half was paid leave, which the policy may rate higher.
			# Unpaid, it earns the plain half day rate instead.
			return flt(row.half_day_credit)
		return flt(row.credit)
	return 0.0


def _resolve_policy(doc):
	"""The enabled policy whose every set filter matches this row.

	Highest priority wins; ties go to the one pinning more scope fields.
	"""
	if not (doc.get("company") and doc.get("employee")):
		return None

	candidates = frappe.get_all(
		POLICY_DOCTYPE,
		filters={"enabled": 1, "company": doc.company},
		fields=["name", "priority", *list(SCOPE_FIELDS)],
	)
	if not candidates:
		return None

	shift = _get_shift_settings(doc)
	employee = frappe.db.get_value("Employee", doc.employee, ["branch", "grade"], as_dict=True) or {}
	actual = {
		"branch": employee.get("branch"),
		"department": doc.get("department"),
		"shift_type": shift.get("name") if shift else None,
		"employee_grade": employee.get("grade"),
	}

	# One query for the whole candidate set; an empty table means every shift.
	pinned = pinned_shifts(POLICY_DOCTYPE, [row.name for row in candidates])

	matches = []
	for row in candidates:
		shifts = pinned.get(row.name)
		if shifts and actual["shift_type"] not in shifts:
			continue
		if any(row.get(f) and row.get(f) != actual.get(f) for f in SCOPE_FIELDS):
			continue
		# A pinned shift list counts toward specificity the way the old single
		# Link did, so a shift rule still beats a company-wide one.
		specificity = sum(1 for f in SCOPE_FIELDS if row.get(f)) + (1 if shifts else 0)
		matches.append((int(row.priority or 0), specificity, row.name))

	if not matches:
		return None

	matches.sort(reverse=True)
	return frappe.get_cached_doc(POLICY_DOCTYPE, matches[0][2])
