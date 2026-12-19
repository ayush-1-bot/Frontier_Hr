"""Short leave: a few hours off, taken against a monthly quota.

hrms has no short leave. Its smallest unit is the Half Day on a Leave
Application, so "two hours off on Tuesday" cannot be asked for at all. This
module adds it: a `Short Leave Policy` says how many short leaves an employee
gets per period and how long one is, and a `Short Leave Request` spends them.

Nothing is allocated and nothing is carried forward. The balance is derived by
summing the period's submitted requests, so a new period starts full and an
unused quota simply stops being reachable -- which is what "expires monthly"
means, with no scheduled job to run and nothing to go stale.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Count, IfNull, Sum
from frappe.utils import cint, flt, get_first_day, get_last_day, getdate

from frontier_hr.policy_scope import pinned_shifts

POLICY_DOCTYPE = "Short Leave Policy"
REQUEST_DOCTYPE = "Short Leave Request"

# Scope filters, most specific first; also the tie-break weight.
SCOPE_FIELDS = ("employee_grade", "department", "branch")

WHOLE_UNIT = "Whole Short Leave"

# What the deduction writes in the Attendance breakup when it takes a short
# leave by itself. Also the Deduct From option that asks it to.
DEDUCTION_SOURCE = "Short Leave"


def resolve_policy(employee, date, shift=None):
	"""The enabled policy whose every set filter matches this employee's day.

	Highest priority wins; ties go to the one pinning more scope fields, so a
	rule for one grade beats a company-wide one without HR numbering them.
	"""
	details = frappe.db.get_value(
		"Employee", employee, ["company", "branch", "department", "grade", "default_shift"], as_dict=True
	)
	if not details:
		return None

	candidates = frappe.get_all(
		POLICY_DOCTYPE,
		filters={"enabled": 1, "company": details.company},
		fields=["name", "priority", *list(SCOPE_FIELDS)],
	)
	if not candidates:
		return None

	actual = {
		"branch": details.branch,
		"department": details.department,
		"employee_grade": details.grade,
	}
	actual_shift = shift or _shift_on(employee, date)

	pinned = pinned_shifts(POLICY_DOCTYPE, [row.name for row in candidates])

	matches = []
	for row in candidates:
		shifts = pinned.get(row.name)
		if shifts and actual_shift not in shifts:
			continue
		if any(row.get(f) and row.get(f) != actual.get(f) for f in SCOPE_FIELDS):
			continue
		specificity = sum(1 for f in SCOPE_FIELDS if row.get(f)) + (1 if shifts else 0)
		matches.append((cint(row.priority), specificity, row.name))

	if not matches:
		return None

	matches.sort(reverse=True)
	return frappe.get_cached_doc(POLICY_DOCTYPE, matches[0][2])


def _shift_on(employee, date):
	"""The shift the employee is actually on that day.

	NOT Employee.default_shift: a Shift Assignment beats the default, so a
	policy pinned to one shift would otherwise accept a request from someone
	the Attendance side then refuses to excuse -- the request approved, the
	lateness still charged, and nothing on either document saying why.

	hrms owns this resolution, so it is asked rather than reimplemented.
	"""
	from frontier_hr.overtime_extension.overrides.attendance import _resolve_shift_name

	# The same resolver the Attendance side uses, so both ends of the feature
	# agree about which shift a day belongs to. hrms's get_employee_shift is
	# not it: that one picks the shift whose clock window contains a given
	# timestamp, so asking it about a day rather than a moment answers "none"
	# for every employee whose shift does not happen to cover that hour.
	return _resolve_shift_name(frappe._dict(employee=employee, attendance_date=getdate(date)))


def period_range(policy, date):
	"""The window the quota is counted over. Nothing crosses it."""
	date = getdate(date)

	if policy.reset_period == "Yearly":
		return date.replace(month=1, day=1), date.replace(month=12, day=31)

	if policy.reset_period == "Payroll Period":
		period = frappe.db.sql(
			"""
			SELECT start_date, end_date FROM `tabPayroll Period`
			WHERE company = %(company)s AND %(date)s BETWEEN start_date AND end_date
			LIMIT 1
			""",
			{"company": policy.company, "date": date},
			as_dict=True,
		)
		if period:
			return period[0].start_date, period[0].end_date
		# No period covers the date: fall back to the month rather than
		# handing out an unlimited quota.

	return get_first_day(date), get_last_day(date)


def units_for(policy, hours):
	"""What a request of this length costs against the quota."""
	if policy.consumption == WHOLE_UNIT:
		# However short the request, it burns a whole short leave -- so two
		# ten minute errands use the month up just as two full ones would.
		return 1.0
	per_unit = flt(policy.hours_per_short_leave)
	return flt(hours) / per_unit if per_unit else 0.0


def charge_for(policy, hours, requests):
	"""Units that much consumption costs against the quota, at today's rate.

	Worked out from the hours taken and the number of requests, never from the
	units stored on each row when it was filed. Those were charged at whatever
	`hours_per_short_leave` was that day: move it from 2 hours to 1.5 and every
	stored figure is a charge at a rate that no longer exists, while
	`remaining_hours` converts what is left back at the new one. Two rates in
	one sum, and a balance that cannot be reconciled with the hours actually
	taken -- 2h 45m spent against a quota reporting 34m still free.

	Deriving it here instead means a change to the policy restates the period
	consistently, which is what an HR user changing that field expects.
	"""
	if policy.consumption == WHOLE_UNIT:
		# However short each one was, it burns a whole short leave, so the
		# number of them is the number of units.
		return flt(requests)
	per_unit = flt(policy.hours_per_short_leave)
	return flt(hours) / per_unit if per_unit else 0.0


# Roles trusted to look at someone else's quota.
HR_ROLES = {"HR Manager", "HR User", "System Manager"}


def _check_read_permission(employee):
	"""Whitelisted, so this is reachable by anyone with a session. Without the
	check an employee could read any colleague's quota by passing their id."""
	if frappe.session.user == "Administrator" or HR_ROLES & set(frappe.get_roles()):
		return
	own = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
	if employee != own:
		frappe.throw(
			_("Not permitted to read another employee's short leave balance."), frappe.PermissionError
		)


def auto_consumed(employee, start, end, ignore_attendance=None):
	"""(hours, rows) the deduction took off the quota without the employee applying.

	A `Short Leave` row in a deduction policy spends quota straight from the
	Attendance breakup instead of raising a request, so the breakup rows are
	the record and have to be counted here -- otherwise the same short leave
	could be spent twice, once by the deduction and once by a request.

	Draft Attendance counts: the deduction reserves on save, like the leave
	rows beside it. Report Only never counts, because it takes nothing.
	"""
	att = frappe.qb.DocType("Attendance")
	row = frappe.qb.DocType("Attendance Deduction Entry")

	query = (
		frappe.qb.from_(row)
		.join(att)
		.on(row.parent == att.name)
		.select(Sum(row.hours), Count(row.name))
		.where(
			(row.parenttype == "Attendance")
			& (row.source == DEDUCTION_SOURCE)
			& (att.employee == employee)
			& (att.docstatus < 2)
			& (IfNull(att.custom_deduction_report_only, 0) == 0)
			& (att.attendance_date >= start)
			& (att.attendance_date <= end)
		)
	)
	if ignore_attendance:
		# The row being recomputed must not read its own consumption, or every
		# re-save would see the balance it had already spent and take less.
		query = query.where(att.name != ignore_attendance)

	hours, rows = query.run()[0]
	return flt(hours), cint(rows)


def balance(employee, date=None, policy=None, ignore_request=None, ignore_attendance=None):
	"""What is left of this employee's quota in the period `date` falls in.

	Only SUBMITTED requests count. A draft reserves nothing, and the balance is
	re-checked on submit, so two drafts cannot both slip through.

	Unpermissioned on purpose: the Attendance deduction runs under whoever
	saved the row, which is not necessarily someone allowed to read the
	employee's quota. `get_balance` is the whitelisted way in.
	"""
	date = getdate(date) if date else getdate(frappe.utils.today())
	policy = policy or resolve_policy(employee, date)
	if not policy:
		return None
	if isinstance(policy, str):
		policy = frappe.get_cached_doc(POLICY_DOCTYPE, policy)

	start, end = period_range(policy, date)

	req = frappe.qb.DocType(REQUEST_DOCTYPE)
	query = (
		frappe.qb.from_(req)
		.select(Sum(req.hours), Count(req.name))
		.where((req.employee == employee) & (req.docstatus == 1) & (req.date >= start) & (req.date <= end))
	)
	if ignore_request:
		query = query.where(req.name != ignore_request)
	hours, rows = query.run()[0]

	allowed = flt(policy.short_leaves_per_period)
	requested = charge_for(policy, hours, rows)
	auto = charge_for(policy, *auto_consumed(employee, start, end, ignore_attendance))
	used = requested + auto
	return frappe._dict(
		policy=policy.name,
		period_start=start,
		period_end=end,
		hours_per_short_leave=flt(policy.hours_per_short_leave),
		consumption=policy.consumption,
		allowed=allowed,
		used=used,
		requested=requested,
		auto_used=auto,
		remaining=max(allowed - used, 0.0),
		remaining_hours=max(allowed - used, 0.0) * flt(policy.hours_per_short_leave),
	)


@frappe.whitelist()
def get_balance(employee, date=None, policy=None, ignore_request=None):
	"""The quota the session is allowed to look at. See `balance`."""
	_check_read_permission(employee)
	return balance(employee, date=date, policy=policy, ignore_request=ignore_request)


@frappe.whitelist(methods=["GET"])
def my_balance(date: str | None = None):
	"""The caller's own quota, for the web form's banner.

	Separate from `get_balance` because a page that may name an employee may
	name a colleague. This one reads the session and nothing else, so there is
	no id to check and nothing to leak.
	"""
	employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
	if not employee:
		return None
	return balance(employee, date=date)


@frappe.whitelist()
def get_requests(employee, limit=10):
	"""This employee's own short leaves, newest first.

	Feeds the mobile app's My Requests list, which hrms builds by calling one
	API per doctype. Same permission rule as the balance: your own, unless HR.
	"""
	_check_read_permission(employee)

	# workflow_state: Pending / Approved / Rejected, from the Short Leave
	# Request Approval workflow. A rejected one is still a draft.
	extra = ["workflow_state"] if frappe.get_meta(REQUEST_DOCTYPE).has_field("workflow_state") else []
	return frappe.get_all(
		REQUEST_DOCTYPE,
		filters={"employee": employee, "docstatus": ["<", 2]},
		fields=[*extra,
			"name",
			"employee",
			"employee_name",
			"date",
			"from_time",
			"to_time",
			"hours",
			"units_consumed",
			"reason",
			"policy",
			"docstatus",
			"creation",
		],
		order_by="creation desc",
		limit=cint(limit) or 10,
	)


def approved_requests(employee, date):
	"""Submitted short leaves for one employee on one day."""
	return frappe.get_all(
		REQUEST_DOCTYPE,
		filters={"employee": employee, "date": getdate(date), "docstatus": 1},
		fields=["name", "from_time", "to_time", "hours", "policy"],
		order_by="from_time",
	)


def _match_policy(candidates, pinned, actual, shift):
	"""The best policy for one employee. Same rule as `resolve_policy`.

	Split out so the bulk path can match in memory instead of asking the
	database once per employee.
	"""
	matches = []
	for row in candidates:
		shifts = pinned.get(row.name)
		if shifts and shift not in shifts:
			continue
		if any(row.get(f) and row.get(f) != actual.get(f) for f in SCOPE_FIELDS):
			continue
		specificity = sum(1 for f in SCOPE_FIELDS if row.get(f)) + (1 if shifts else 0)
		matches.append((cint(row.priority), specificity, row.name, row))
	if not matches:
		return None
	matches.sort(key=lambda m: (m[0], m[1], m[2]), reverse=True)
	return matches[0][3]


def _shifts_on(employees, date):
	"""{employee: shift} for one date, in one query.

	Mirrors `_resolve_shift_name`'s fallbacks: a submitted active Shift
	Assignment covering the date, else Employee.default_shift. Only called when
	some candidate policy actually pins shifts, since otherwise the answer
	cannot change which policy matches.
	"""
	rows = frappe.get_all(
		"Shift Assignment",
		filters={
			"employee": ["in", list(employees)],
			"docstatus": 1,
			"status": "Active",
			"start_date": ["<=", date],
		},
		or_filters=[["end_date", ">=", date], ["end_date", "is", "not set"]],
		fields=["employee", "shift_type", "start_date"],
		order_by="start_date desc",
	)
	# Latest assignment wins, so keep the first seen of each employee.
	found = {}
	for row in rows:
		found.setdefault(row.employee, row.shift_type)
	return found


def _used_by_employee(employees, start, end):
	"""{employee: (hours, requests)} spent by submitted requests, one query.

	Hours and a count, not the stored units: see `charge_for`.
	"""
	req = frappe.qb.DocType(REQUEST_DOCTYPE)
	rows = (
		frappe.qb.from_(req)
		.select(req.employee, Sum(req.hours).as_("hours"), Count(req.name).as_("rows"))
		.where(
			(req.employee.isin(list(employees)))
			& (req.docstatus == 1)
			& (req.date >= start)
			& (req.date <= end)
		)
		.groupby(req.employee)
	).run(as_dict=True)
	return {row.employee: (flt(row.hours), cint(row.rows)) for row in rows}


def _auto_used_by_employee(employees, start, end):
	"""{employee: (hours, rows)} the deduction spent without a request, one query.

	The bulk twin of `auto_consumed`; same filters, grouped instead of summed
	for one employee.
	"""
	att = frappe.qb.DocType("Attendance")
	row = frappe.qb.DocType("Attendance Deduction Entry")
	rows = (
		frappe.qb.from_(row)
		.join(att)
		.on(row.parent == att.name)
		.select(att.employee, Sum(row.hours).as_("hours"), Count(row.name).as_("rows"))
		.where(
			(row.parenttype == "Attendance")
			& (row.source == DEDUCTION_SOURCE)
			& (att.employee.isin(list(employees)))
			& (att.docstatus < 2)
			& (IfNull(att.custom_deduction_report_only, 0) == 0)
			& (att.attendance_date >= start)
			& (att.attendance_date <= end)
		)
		.groupby(att.employee)
	).run(as_dict=True)
	return {row.employee: (flt(row.hours), cint(row.rows)) for row in rows}


def bulk_balance(employees, date=None):
	"""{employee: balance} for many employees, in a fixed number of queries.

	`balance` asks the database four times per employee, which a report over a
	few hundred people cannot afford. This resolves every policy in memory and
	then runs two aggregates per distinct quota period -- normally one period,
	because a site rarely mixes monthly and yearly policies.

	Employees with no policy are left out of the result, exactly as `balance`
	returns None for them.
	"""
	employees = [e for e in dict.fromkeys(employees) if e]
	if not employees:
		return {}
	date = getdate(date) if date else getdate(frappe.utils.today())

	details = frappe.get_all(
		"Employee",
		filters={"name": ["in", employees]},
		fields=["name", "company", "branch", "department", "grade", "default_shift"],
	)
	if not details:
		return {}

	candidates = frappe.get_all(
		POLICY_DOCTYPE,
		filters={"enabled": 1, "company": ["in", list({d.company for d in details})]},
		fields=[
			"name",
			"priority",
			"company",
			"reset_period",
			"consumption",
			"hours_per_short_leave",
			"short_leaves_per_period",
			*list(SCOPE_FIELDS),
		],
	)
	if not candidates:
		return {}

	by_company = {}
	for row in candidates:
		by_company.setdefault(row.company, []).append(row)

	pinned = pinned_shifts(POLICY_DOCTYPE, [row.name for row in candidates])
	shifts = _shifts_on([d.name for d in details], date) if pinned else {}

	# employee -> policy row, and the periods those policies imply
	chosen, periods = {}, {}
	for d in details:
		policy = _match_policy(
			by_company.get(d.company) or [],
			pinned,
			{"branch": d.branch, "department": d.department, "employee_grade": d.grade},
			shifts.get(d.name) or d.default_shift,
		)
		if not policy:
			continue
		chosen[d.name] = policy
		periods.setdefault(period_range(policy, date), []).append(d.name)

	out = {}
	for (start, end), group in periods.items():
		requested = _used_by_employee(group, start, end)
		auto = _auto_used_by_employee(group, start, end)
		for employee in group:
			policy = chosen[employee]
			allowed = flt(policy.short_leaves_per_period)
			spent = charge_for(policy, *requested.get(employee, (0.0, 0)))
			auto_spent = charge_for(policy, *auto.get(employee, (0.0, 0)))
			used = spent + auto_spent
			remaining = max(allowed - used, 0.0)
			out[employee] = frappe._dict(
				policy=policy.name,
				period_start=start,
				period_end=end,
				hours_per_short_leave=flt(policy.hours_per_short_leave),
				consumption=policy.consumption,
				allowed=allowed,
				used=used,
				requested=spent,
				auto_used=auto_spent,
				remaining=remaining,
				remaining_hours=remaining * flt(policy.hours_per_short_leave),
			)
	return out
