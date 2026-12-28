# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

"""Mail each employee their own attendance figures, weekly or monthly.

The figures are the Consolidate Out and In report's, asked for once for the
whole company and then split per employee, so the mail and the report can
never disagree and the report is not run once per person.

Everything is read from `Attendance Digest Settings`: whether to send at all,
which day, which period, who the monthly one goes to, whether the grace period
counts, whether short leave counts, whether the short leave balance is shown,
and whether to bother someone whose week was clean.
"""

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	add_months,
	cint,
	get_datetime,
	get_first_day,
	get_last_day,
	getdate,
	now_datetime,
	nowdate,
)

from frontier_hr.deduction_policy.report.consolidate_out_and_in.consolidate_out_and_in import (
	_signed,
)
from frontier_hr.deduction_policy.report.consolidate_out_and_in.consolidate_out_and_in import (
	execute as run_report,
)

SETTINGS = "Attendance Digest Settings"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Rows shown in the mail, in this order. Translated where they are rendered,
# not here: a module-level _() is resolved once at import, in whatever language
# the first worker happened to load, and then every reader gets that one.
LINES = [
	("Late Coming", "gross_late_display"),
	("Already Deducted", "deducted_display"),
	("Late Outstanding", "net_late_display"),
	("Early Going", "early_out_display"),
	("Early Entry", "early_entry_display"),
	("Late Exit", "late_exit_display"),
]

# The quota left over. Which of the two it is depends on whether it was counted
# in the net: once it is in there, the line is a balance HR chooses to show;
# while it is not, it is time the employee still has and the mail would
# otherwise never mention.
SHORT_LEAVE_LINE = ("Short Leave Left (Hours)", "short_leave_remaining_display")
PENDING_SHORT_LEAVE_LINE = ("Pending Short Leave", "short_leave_remaining_display")


# One row per employee is too wide for a mail with all of LINES, so the
# roll-up carries the figures a manager acts on and leaves the breakdown to
# the report itself.
ROLL_UP_LINES = [
	("Late Coming", "gross_late_display"),
	("Early Going", "early_out_display"),
	("Early Entry", "early_entry_display"),
	("Late Exit", "late_exit_display"),
]


def run_if_due():
	"""Scheduler entry point, called hourly. Costs one Singles read when off."""
	settings = frappe.get_single(SETTINGS)
	if not cint(settings.enabled):
		return

	now = now_datetime()
	if not _past_send_time(settings, now):
		return

	for kind in ("weekly", "monthly"):
		if not _is_due(settings, kind, now):
			continue
		try:
			send_digest(kind, settings)
		except Exception:
			# A scheduled job swallows nothing by default, and a caught error is
			# not rolled back, so the partial work would otherwise be committed.
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), f"Attendance Digest ({kind}) Failed")
		else:
			# Stamped only on success, so a failure retries on the next tick
			# instead of being marked done and skipped until next week.
			frappe.db.set_value(SETTINGS, None, f"last_{kind}_run", now, update_modified=False)
			frappe.db.commit()


def _past_send_time(settings, now):
	send_hour, send_minute = cint(settings.send_hour), cint(settings.send_minute)
	return not (now.hour < send_hour or (now.hour == send_hour and now.minute < send_minute))


def _is_due(settings, kind, now):
	"""Is this schedule on, is today its day, and has it not already run today?"""
	if not cint(settings.get(f"{kind}_enabled")):
		return False

	if kind == "weekly":
		wanted = settings.weekly_day or "Monday"
		if WEEKDAYS[now.weekday()] != wanted:
			return False
	else:
		if now.day != cint(settings.monthly_day or 1):
			return False

	last = settings.get(f"last_{kind}_run")
	return not (last and get_datetime(last).date() == now.date())


def period_for(settings, kind, today=None):
	"""(from_date, to_date, label) the mail covers."""
	today = getdate(today or nowdate())

	if kind == "weekly":
		choice = settings.weekly_period or "Last 7 Days"
		if choice == "Previous Week":
			# Monday to Sunday of the week before this one.
			this_monday = add_days(today, -today.weekday())
			start = add_days(this_monday, -7)
			return start, add_days(start, 6), _("Previous Week")
		if choice == "This Week So Far":
			return add_days(today, -today.weekday()), today, _("This Week")
		if choice == "Month So Far":
			# Sent on a Monday, covering the 1st of this month up to today.
			return get_first_day(today), today, _("This Month")
		return add_days(today, -7), add_days(today, -1), _("Last 7 Days")

	if (settings.monthly_period or "Previous Month") == "This Month So Far":
		return get_first_day(today), today, _("This Month")
	previous = add_months(today, -1)
	start = get_first_day(previous)
	return start, get_last_day(previous), start.strftime("%B %Y")


def send_digest(kind, settings=None):
	"""Build the figures once, then mail each employee their own row."""
	settings = settings or frappe.get_single(SETTINGS)
	start, end, label = period_for(settings, kind)

	filters = {
		"from_date": start,
		"to_date": end,
		"consider_grace_period": cint(settings.consider_grace_period),
		"include_short_leave": _short_leave_applies(settings, end),
	}
	if settings.company:
		filters["company"] = settings.company

	_columns, rows, _msg, _chart, _summary = run_report(filters)
	by_employee = {row.employee: row for row in rows}

	sent = 0
	recipients = _roll_up_recipients(kind, settings)
	branches = _branch_map(rows) if any(person.branches for person in recipients) else {}
	for person in recipients:
		sent += _send_roll_up(settings, person, rows, branches, label, start, end)

	for employee, email in _audience(kind, settings).items():
		row = by_employee.get(employee)
		if not row and cint(settings.skip_if_nothing_to_report):
			continue
		if row and cint(settings.skip_if_nothing_to_report) and not _has_something(row):
			continue
		_send_one(settings, email, row, employee, label, start, end)
		sent += 1

	frappe.logger().info(f"Attendance Digest ({kind}): mailed {sent} of {len(rows)} employees for {label}")
	return sent


def _short_leave_applies(settings, end):
	"""Whether the unspent short leave counts in this mail's net figure.

	The quota is a monthly one. Counting what is left of it in a weekly mail
	shows the same hours again every week, and shows them before the month has
	had the chance to spend them. With this on, only a mail whose period ends
	the month settles it.
	"""
	if not cint(settings.include_short_leave):
		return 0
	if not cint(settings.short_leave_at_month_end_only):
		return 1
	return 1 if getdate(end) == get_last_day(end) else 0


def _audience(kind, settings):
	"""{employee: email} mailed their own row. Only employees with a work email.

	The monthly schedule mails everyone who is not in the recipients table:
	those people get the whole branch instead, through _send_roll_up, and
	mailing them their own row as well would say the same thing twice.
	"""
	if kind == "monthly" and not cint(settings.monthly_to_all_employees):
		return {}

	conditions = {"status": "Active"}
	if settings.company:
		conditions["company"] = settings.company

	people = frappe.get_all(
		"Employee", filters=conditions, fields=["name", "user_id", "company_email", "personal_email"]
	)
	if kind == "monthly":
		listed = {row.employee for row in settings.monthly_recipients or [] if row.employee}
		people = [person for person in people if person.name not in listed]
	# user_id first: it is the address the employee signs in with, and the one
	# HR keeps current. The others are a fallback, not a preference.
	return {
		person.name: person.user_id or person.company_email or person.personal_email
		for person in people
		if person.user_id or person.company_email or person.personal_email
	}


def _roll_up_recipients(kind, settings):
	"""The monthly recipients table, as [{employee, email, branch}].

	They are mailed everyone's figures rather than their own, so the table is
	where HR puts the people who answer for a branch.
	"""
	if kind != "monthly":
		return []

	# One row per branch, so the same person listed twice covers both. A row
	# with no branch means the whole company, and an empty set says so.
	wanted = {}
	for row in settings.monthly_recipients or []:
		if not row.employee:
			continue
		if not row.branch:
			wanted[row.employee] = None
		elif row.employee not in wanted:
			wanted[row.employee] = {row.branch}
		elif wanted[row.employee] is not None:
			wanted[row.employee].add(row.branch)
	if not wanted:
		return []

	people = frappe.get_all(
		"Employee",
		filters={"name": ["in", list(wanted)], "status": "Active"},
		fields=["name", "employee_name", "user_id", "company_email", "personal_email"],
	)
	out = []
	for person in people:
		email = person.user_id or person.company_email or person.personal_email
		if not email:
			continue
		out.append(
			frappe._dict(
				employee=person.name,
				employee_name=person.employee_name,
				email=email,
				branches=wanted[person.name] or None,
			)
		)
	return out


def _branch_map(rows):
	"""{employee: branch} for the employees in the report, in one query."""
	names = [row.employee for row in rows]
	if not names:
		return {}
	return {
		person.name: person.branch
		for person in frappe.get_all("Employee", filters={"name": ["in", names]}, fields=["name", "branch"])
	}


def _send_roll_up(settings, person, rows, branches, period, start, end):
	"""One mail holding every employee's figures, for this person's branches."""
	if person.branches:
		wanted = [row for row in rows if branches.get(row.employee) in person.branches]
	else:
		wanted = rows
	if not wanted and cint(settings.skip_if_nothing_to_report):
		return 0

	scope = ", ".join(sorted(person.branches)) if person.branches else (settings.company or "")
	context = {"period": period, "employee_name": scope, "company": settings.company or ""}
	frappe.sendmail(
		recipients=[person.email],
		subject=_fill(settings.subject or _("Your attendance summary: {period}"), context),
		message=_roll_up_body(settings, wanted, scope, context, start, end),
		reference_doctype=None,
		reference_name=None,
		now=False,
	)
	return 1


def _roll_up_body(settings, rows, scope, context, start, end):
	intro = _fill(settings.intro_message or "", context)
	parts = [f"<p>{frappe.utils.escape_html(intro)}</p>"] if intro else []
	parts.append(
		"<p>{0}</p>".format(
			_("Attendance summary for {0}, {1} to {2}.").format(
				frappe.utils.escape_html(scope or _("all branches")),
				frappe.utils.format_date(start),
				frappe.utils.format_date(end),
			)
		)
	)
	if not rows:
		parts.append(f"<p>{_('No attendance was recorded in this period.')}</p>")
		return "".join(parts)

	# The same short leave rule the one-employee mail follows, so a branch head
	# is shown what each person was mailed about themselves.
	lines = list(ROLL_UP_LINES)
	short_leave_in_net = _short_leave_applies(settings, end)
	if short_leave_in_net:
		if cint(settings.show_short_leave_balance):
			lines.append(SHORT_LEAVE_LINE)
	else:
		lines.append(PENDING_SHORT_LEAVE_LINE)

	headings = [_("Employee")] + [_(heading) for heading, _field in lines] + [_("Net")]
	if not short_leave_in_net:
		headings.append(_("Net After Short Leave"))
	head = "".join(
		"<th style='padding:4px 12px 4px 0;text-align:left;border-bottom:1px solid #d1d5db'>{0}</th>".format(
			heading
		)
		for heading in headings
	)

	body = []
	for row in rows:
		cells = [
			"<td style='padding:4px 12px 4px 0'>{0}</td>".format(
				frappe.utils.escape_html(str(row.employee_name or row.employee or ""))
			)
		]
		cells += [
			"<td style='padding:4px 12px 4px 0;text-align:right'>{0}</td>".format(
				frappe.utils.escape_html(str(row.get(field) or "0m"))
			)
			for _heading, field in lines
		]
		# net_adjustment is built by the report and is already escaped markup.
		nets = [row.net_adjustment]
		if not short_leave_in_net:
			# What Net would read with Apply Short Leave on.
			nets.append(_signed(cint(row.net_adjustment_minutes) + cint(row.short_leave_remaining_minutes)))
		cells += [
			f"<td style='padding:4px 12px 4px 0;text-align:right;white-space:nowrap'>{net}</td>"
			for net in nets
		]
		body.append("<tr>{0}</tr>".format("".join(cells)))

	parts.append(
		"<table style='border-collapse:collapse'><tr>{0}</tr>{1}</table>".format(head, "".join(body))
	)
	return "".join(parts)


def _has_something(row):
	"""Anything worth a mail: time owed, time given back, or a skipped day."""
	return any(
		cint(row.get(field))
		for field in ("gross_late", "deducted", "early_out", "early_entry", "late_exit", "skipped_days")
	)


def _send_one(settings, email, row, employee, label, start, end):
	context = {
		"period": label,
		"employee_name": (row.employee_name if row else None)
		or frappe.db.get_value("Employee", employee, "employee_name")
		or "",
		"company": settings.company or (row.company if row else "") or "",
	}
	subject = _fill(settings.subject or _("Your attendance summary: {period}"), context)

	frappe.sendmail(
		recipients=[email],
		subject=subject,
		message=_body(settings, row, context, start, end),
		# The scheduler has no request to attach the mail to, and a digest is
		# not tied to one document.
		reference_doctype=None,
		reference_name=None,
		now=False,
	)


def _fill(template, context):
	"""Replace the three placeholders. Deliberately not Jinja: this string is
	edited by HR in a Data field, and a template engine there is a way to read
	anything the rendering context can reach."""
	out = template
	for key, value in context.items():
		out = out.replace("{" + key + "}", str(value or ""))
	return out


def _body(settings, row, context, start, end):
	intro = _fill(settings.intro_message or "", context)
	parts = [f"<p>{frappe.utils.escape_html(intro)}</p>"] if intro else []
	parts.append(
		"<p>{0}</p>".format(
			_("Attendance summary for {0}, {1} to {2}.").format(
				frappe.utils.escape_html(context["employee_name"]),
				frappe.utils.format_date(start),
				frappe.utils.format_date(end),
			)
		)
	)

	if not row:
		parts.append(f"<p>{_('No attendance was recorded for you in this period.')}</p>")
		return "".join(parts)

	lines = list(LINES)
	if _short_leave_applies(settings, end):
		# Already inside the net figure, so the line is a balance and optional.
		if cint(settings.show_short_leave_balance):
			lines.append(SHORT_LEAVE_LINE)
	else:
		# Not counted anywhere else, so it is shown on its own rather than lost.
		lines.append(PENDING_SHORT_LEAVE_LINE)

	cells = "".join(
		"<tr><td style='padding:4px 12px 4px 0'>{0}</td>"
		"<td style='padding:4px 0;text-align:right'><b>{1}</b></td></tr>".format(
			_(label), frappe.utils.escape_html(str(row.get(field) or "0m"))
		)
		for label, field in lines
	)
	parts.append(f"<table style='border-collapse:collapse'>{cells}</table>")

	# net_adjustment is built by the report and is already escaped markup.
	parts.append("<p>{0} {1}</p>".format(_("Net adjustment:"), row.net_adjustment))

	if cint(row.skipped_days):
		parts.append(
			"<p style='color:#b45309'>{0}</p>".format(
				_(
					"{0} day(s) could not be measured because only one punch was recorded. "
					"Please ask HR to correct them."
				).format(cint(row.skipped_days))
			)
		)
	return "".join(parts)


@frappe.whitelist()
def send_now(kind: str):
	"""Send a digest immediately, for checking the settings before a schedule runs."""
	if kind not in ("weekly", "monthly"):
		frappe.throw(_("Unknown digest type: {0}").format(kind))
	frappe.only_for(["HR Manager", "System Manager"])

	frappe.enqueue(
		"frontier_hr.deduction_policy.attendance_digest.send_digest",
		queue="long",
		timeout=1800,
		kind=kind,
	)
	return _("Queued. The digest is being sent in the background.")
