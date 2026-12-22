"""
Sync Counter — run leave accrual over past attendance, on demand
----------------------------------------------------------------
Accrual normally happens as each Attendance is submitted. That leaves two
gaps HR has no way to close from the desk:

  * days submitted before a policy existed, or before its rules were corrected
  * days whose Attendance arrived late (a delayed biometric sync), after the
    submit hook had already run for that date

`backfill.py` covers both from the command line. This module is the same work
driven from the policy form: set "Sync Counter From" and press the button.

Nothing here decides what a day is worth. Every rule - the credit table, Count
Holidays, Count Weekly Offs, Paid Leave Only, the threshold, the per-period cap,
the Leave Type's waiting period and ceiling - is read by the existing engine in
overrides/attendance.py and tasks.py. This module only chooses which days to
hand it.

IDEMPOTENCE
    Attendance days are filtered on `custom_accrual_counted = 0`, so a day the
    engine has already judged is never offered again. Pressing the button twice
    is a no-op; pressing it after a late Attendance arrives picks up that one
    row and nothing else. There is no date watermark on this side, deliberately:
    a watermark would make a late-arriving day for an already-synced date
    permanently invisible.

    Holidays and weekly offs have no Attendance row to tick, so they keep the
    Employee watermark (`custom_attendance_credit_upto`) that
    tasks.credit_non_working_days has always used. That watermark only moves
    forward, so re-syncing an older date credits no further non-working days.
    Reported in the summary rather than hidden.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_link_to_form, getdate, now, today

from frontier_hr.leave_accrual.overrides import attendance as engine

# Past this many unjudged days one request cannot finish inside a web worker's
# timeout, so the work moves to the long queue.
BACKGROUND_THRESHOLD = 400

# Days per commit on the background path. Small enough that a failure loses
# little, large enough that the commit itself is not the cost.
COMMIT_BATCH = 200

# Hand-picked days judged inside the request. Past this the list action queues
# the same work instead of holding a web worker open.
MAX_INLINE_RESYNC = 100


def _candidate_days(policy, employee=None, since=None):
	"""Submitted Attendance from `since` to today that the engine has not judged.

	`since` is a floor, not a ceiling: "Sync Counter From 1 Nov" means November
	onward. Today is the ceiling, always -- a day that has not happened cannot
	have been worked, and an Attendance row dated ahead would otherwise credit
	the counter early.

	Filtered as far as the database can: company, date, the counted flag and the
	optional single employee. The policy's remaining scope - branch, department,
	grade, shift - cannot be expressed here, because resolving a row's shift
	walks Shift Assignment and Employee.default_shift. `_resolve_policy` settles
	that per row in `_sync_attendance`, exactly as backfill.py does.
	"""
	filters = {
		"docstatus": 1,
		"company": policy.company,
		"attendance_date": ["between", [since, getdate(today())]],
		"custom_accrual_counted": 0,
	}
	if employee:
		filters["employee"] = employee

	return frappe.get_all(
		"Attendance",
		filters=filters,
		fields=["name", "employee", "employee_name", "attendance_date", "status"],
		# Oldest first so a grant is logged against the day that earned it and
		# the per-period reset sees the months in order.
		order_by="attendance_date asc, employee asc",
	)


def preview(policy_name: str) -> dict:
	"""What a sync would do. Reads only; writes nothing."""
	policy = frappe.get_doc(engine.POLICY_DOCTYPE, policy_name)
	policy.check_permission("read")
	since = _validate_from(policy)

	rows = _candidate_days(policy, policy.sync_employee, since)

	per_employee, in_scope, out_of_scope = {}, 0, 0
	for row in rows:
		doc = frappe.get_doc("Attendance", row.name)
		if (engine._resolve_policy(doc) or {}).get("name") != policy.name:
			out_of_scope += 1
			continue
		in_scope += 1
		credit = engine._credit_for(doc, policy)
		bucket = per_employee.setdefault(
			row.employee, {"employee_name": row.employee_name, "days": 0, "credit": 0.0}
		)
		bucket["days"] += 1
		bucket["credit"] = flt(bucket["credit"] + credit, 3)

	return {
		"since": str(since),
		"upto": str(getdate(today())),
		"unjudged": len(rows),
		"in_scope": in_scope,
		"out_of_scope": out_of_scope,
		"background": in_scope > BACKGROUND_THRESHOLD,
		"employees": sorted(per_employee.values(), key=lambda row: row["employee_name"] or ""),
		"non_working_days": bool(cint(policy.credit_holidays) or cint(policy.credit_weekly_offs)),
	}


def run(policy_name: str, employee: str | None = None, since=None, commit: bool = False) -> dict:
	"""Judge every unjudged day from `since` to today, then the non-working days.

	`commit` is only ever True on the background path - see the module docstring
	of frappe.db.commit usage: a request must not commit mid-way, or a later
	failure leaves the counter advanced for some employees and not others.
	"""
	policy = frappe.get_doc(engine.POLICY_DOCTYPE, policy_name)
	since = getdate(since) if since else _validate_from(policy)
	employee = employee or policy.sync_employee

	counted, skipped, failed = _sync_attendance(policy, employee, since, commit)
	non_working = _sync_non_working_days(policy, employee)

	summary = _format_summary(since, counted, skipped, failed, non_working)
	policy.db_set("last_synced_on", now(), update_modified=False)
	policy.db_set("last_sync_summary", summary, update_modified=False)

	return {
		"counted": counted,
		"skipped": skipped,
		"failed": failed,
		"non_working": non_working,
		"summary": summary,
	}


def _sync_attendance(policy, employee, since, commit):
	counted = skipped = failed = 0

	for index, row in enumerate(_candidate_days(policy, employee, since), start=1):
		# A savepoint per day: one bad row - a missing allocation, a Leave Type
		# deleted under it - must not discard the days already judged in this
		# batch. A bare rollback() here would do exactly that.
		frappe.db.savepoint("accrual_sync_day")
		try:
			doc = frappe.get_doc("Attendance", row.name)
			if (engine._resolve_policy(doc) or {}).get("name") != policy.name:
				skipped += 1
				continue
			engine.accrue_on_submit(doc)
			counted += 1
		except Exception:
			frappe.db.rollback(save_point="accrual_sync_day")
			failed += 1
			frappe.log_error(
				frappe.get_traceback(),
				f"Leave Accrual Sync: {row.name} ({policy.name})",
			)

		if commit and index % COMMIT_BATCH == 0:
			# Background path only. Committing in batches keeps row locks short
			# and means a crash costs one batch, not the whole run.
			frappe.db.commit()  # nosemgrep

	if commit:
		frappe.db.commit()  # nosemgrep

	return counted, skipped, failed


def _sync_non_working_days(policy, employee):
	"""Credit holidays and weekly offs, if this policy counts them.

	Always walked to today, never to the Sync Counter From date. The walk starts
	at the employee's own watermark and that watermark only moves forward, so a
	from-date earlier than it credits nothing extra -- there is no row to tick on
	a holiday, so re-crediting one cannot be made safe. Said plainly in the
	summary rather than left to be discovered.

	Both switches live on the policy, so a site that counts public holidays but
	not Sundays gets exactly that - the decision is read inside
	tasks._credit_day, not duplicated here. Called once per sync rather than per
	employee, because the task already loops employees itself.
	"""
	if not (cint(policy.credit_holidays) or cint(policy.credit_weekly_offs)):
		return None

	from frontier_hr.leave_accrual import tasks

	try:
		return tasks.credit_non_working_days(date_str=str(getdate(today())), employee=employee)
	except Exception:
		frappe.log_error(frappe.get_traceback(), f"Leave Accrual Sync: non-working days ({policy.name})")
		return None


def _format_summary(since, counted, skipped, failed, non_working):
	lines = [
		f"From {since} to {getdate(today())}",
		f"Counted: {counted}",
		f"Skipped (another policy owns the day): {skipped}",
	]
	if failed:
		lines.append(f"Failed: {failed} - see the Error Log")
	if non_working:
		lines.append(
			f"Non-working days credited: {non_working.get('credited', 0)} "
			f"of {non_working.get('walked', 0)} walked, watermark now "
			f"{non_working.get('upto')}"
		)
	return "\n".join(lines)


def _validate_from(policy):
	if not policy.sync_from_date:
		frappe.throw(_("Set {0} first.").format(frappe.bold(_("Sync Counter From"))))

	since = getdate(policy.sync_from_date)
	if since > getdate(today()):
		# Nothing can be earned after today, so a future floor selects no days at
		# all. Refused rather than reported as a sync that counted nothing.
		frappe.throw(_("{0} cannot be in the future.").format(frappe.bold(_("Sync Counter From"))))
	return since


def run_in_background(policy_name: str, employee: str | None, since: str, requested_by: str):
	"""Worker entry point. Commits in batches and pings the requester."""
	try:
		result = run(policy_name, employee=employee, since=since, commit=True)
		frappe.publish_realtime(
			"accrual_sync_done",
			{
				"policy": policy_name,
				"link": get_link_to_form(engine.POLICY_DOCTYPE, policy_name),
				"summary": result["summary"],
			},
			user=requested_by,
		)
	except Exception:
		# A caught error is not auto-rolled back in a job, so the partial work of
		# the failing batch would otherwise commit when the worker returns.
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), f"Leave Accrual Sync failed: {policy_name}")
		frappe.publish_realtime("accrual_sync_failed", {"policy": policy_name}, user=requested_by)


@frappe.whitelist(methods=["POST"])
def resync_days(names: list[str] | str) -> dict:
	"""Judge the chosen Attendance days again, whatever the counted flag says.

	The policy's Sync Counter only offers days nothing has judged yet, which is
	right for catching up but useless after a rule changes: a credit row added,
	Paid Leave Only switched, a Leave Type corrected. The days that then need
	looking at are exactly the ones already marked counted, and nothing on the
	desk could reach them.

	Every branch of the engine is delta-based -- `accrue_on_submit` moves the
	counter by `credit - already` -- so a day whose worth has not changed costs
	a read and writes nothing. Running this on the same rows twice is a no-op.
	"""
	if "HR Manager" not in frappe.get_roles():
		frappe.throw(_("Only HR Manager can sync the accrual counter."), frappe.PermissionError)

	names = frappe.parse_json(names) if isinstance(names, str) else names
	names = [name for name in dict.fromkeys(names or []) if name]
	if not names:
		frappe.throw(_("Select at least one Attendance."))

	if len(names) > MAX_INLINE_RESYNC:
		frappe.enqueue(
			"frontier_hr.leave_accrual.sync.resync_in_background",
			queue="long",
			timeout=3600,
			names=names,
			requested_by=frappe.session.user,
		)
		return {"queued": len(names)}

	return _resync(names)


def resync_in_background(names, requested_by=None):
	"""The same work off the request, with a note to whoever asked for it."""
	result = _resync(names)
	frappe.db.commit()  # nosemgrep: background job, so the note below outlives it
	if requested_by:
		frappe.publish_realtime(
			"msgprint",
			_("Sync Counter: {0}").format(_summarise_resync(result)),
			user=requested_by,
		)


def _resync(names):
	"""Re-judge each day under its own savepoint and report what happened."""
	counted = skipped = failed = 0
	moved = 0.0

	for name in names:
		# One bad row -- a deleted Leave Type, a missing allocation -- must not
		# discard the days already judged in this batch.
		frappe.db.savepoint("accrual_resync_day")
		try:
			doc = frappe.get_doc("Attendance", name)
			doc.check_permission("read")
			if doc.docstatus != 1:
				skipped += 1
				continue
			if not engine._resolve_policy(doc):
				skipped += 1
				continue
			before = flt(doc.get("custom_accrual_credit_days"))
			engine.accrue_on_submit(doc)
			after = flt(frappe.db.get_value("Attendance", name, "custom_accrual_credit_days"))
			moved += after - before
			counted += 1
		except Exception:
			frappe.db.rollback(save_point="accrual_resync_day")
			failed += 1
			frappe.log_error(frappe.get_traceback(), f"Leave Accrual Resync: {name}")

	return {"counted": counted, "skipped": skipped, "failed": failed, "moved": flt(moved, 3)}


def _summarise_resync(result):
	parts = [
		_("Counted: {0}").format(result["counted"]),
		_("Counter moved by: {0}").format(flt(result["moved"], 3)),
	]
	if result["skipped"]:
		parts.append(_("Skipped (not submitted, or no policy): {0}").format(result["skipped"]))
	if result["failed"]:
		parts.append(_("Failed: {0}").format(result["failed"]))
	return " · ".join(parts)
