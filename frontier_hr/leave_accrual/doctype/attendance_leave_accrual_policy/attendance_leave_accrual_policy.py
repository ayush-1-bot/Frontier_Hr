# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from frontier_hr.policy_scope import dedupe_shifts, fold_legacy_shift


class AttendanceLeaveAccrualPolicy(Document):
	def validate(self):
		fold_legacy_shift(self)
		dedupe_shifts(self)
		self.validate_credits()
		self.validate_threshold()
		self.validate_leave_type()

	def validate_credits(self):
		"""A status listed twice would credit a day twice over."""
		seen = set()
		for row in self.credits:
			if row.attendance_status in seen:
				frappe.throw(
					_("Row #{0}: {1} is listed more than once.").format(row.idx, row.attendance_status)
				)
			seen.add(row.attendance_status)

		if not any(flt(row.credit) or flt(row.half_day_credit) for row in self.credits):
			frappe.throw(_("At least one status must earn credit, or the counter can never move."))

	def validate_leave_type(self):
		"""Refuse a Leave Type that cannot sensibly be earned by attendance.

		The three settings below each make the grant wrong rather than merely
		unusual, and none of them shows up as an error later -- the leave is
		granted and the damage is quiet:

		  Is Leave Without Pay   unpaid time cannot be earned by working; the
		                         employee would build up leave that pays nothing
		  Is Compensatory        hrms allocates these from a Compensatory Leave
		                         Request, so attendance would grant them twice
		  Is Earned Leave        hrms's own allocate_earned_leaves scheduler
		                         already accrues these on a frequency, so every
		                         grant here is on top of one hrms made

		`applicable_after` and `max_leaves_allowed` are read at the time of the
		grant instead, in leave_accrual/overrides/attendance.py: they change how
		much is granted and when, not whether the type may be used at all.
		"""
		if not self.leave_type:
			return

		settings = frappe.get_cached_value(
			"Leave Type", self.leave_type, ["is_lwp", "is_compensatory", "is_earned_leave"], as_dict=True
		)
		reasons = {
			"is_lwp": _("is Leave Without Pay, which cannot be earned by working"),
			"is_compensatory": _("is compensatory, and is allocated from a Compensatory Leave Request"),
			"is_earned_leave": _("is an hrms earned leave, which hrms already accrues on its own schedule"),
		}
		for field, reason in reasons.items():
			if cint(settings.get(field)):
				frappe.throw(
					_("{0} {1}. Choose a plain leave type for attendance accrual.").format(
						frappe.bold(self.leave_type), reason
					)
				)

	@frappe.whitelist(methods=["POST"])
	def preview_sync(self) -> dict:
		"""What Sync Counter would do. Reads only."""
		from frontier_hr.leave_accrual import sync

		self.check_permission("read")
		return sync.preview(self.name)

	@frappe.whitelist(methods=["POST"])
	def sync_counter(self) -> dict:
		"""Judge every unjudged day from `sync_from_date` to today, crediting the counter.

		POST, not GET: it writes, and a GET request is not committed.

		Granting leave is not a read-only correction, so this asks for HR Manager
		on top of write permission on the policy - the same bar
		delayed_attendance_fix uses for rewriting attendance.
		"""
		from frontier_hr.leave_accrual import sync

		self.check_permission("write")
		if "HR Manager" not in frappe.get_roles():
			frappe.throw(_("Only HR Manager can sync the accrual counter."), frappe.PermissionError)

		since = sync._validate_from(self)
		pending = sync.preview(self.name)

		if pending["in_scope"] > sync.BACKGROUND_THRESHOLD:
			# Too many days to judge inside a request. Each day loads an
			# Attendance, resolves its policy and may open a Leave Allocation.
			job = frappe.enqueue(
				"frontier_hr.leave_accrual.sync.run_in_background",
				queue="long",
				timeout=7200,
				job_id=f"accrual_sync::{self.name}",
				deduplicate=True,
				policy_name=self.name,
				employee=self.sync_employee,
				since=str(since),
				requested_by=frappe.session.user,
			)
			# deduplicate=True returns None when a job with this id is already
			# queued or running (frappe.utils.background_jobs.enqueue). Say so
			# instead of reporting a second run that was never started - and
			# never touch job.id without this check, which is the bug behind
			# hrms shift_type.py's "NoneType has no attribute 'id'".
			return {
				"queued": bool(job),
				"already_running": not job,
				"in_scope": pending["in_scope"],
			}

		result = sync.run(self.name, employee=self.sync_employee, since=since)
		result["queued"] = False
		return result

	def validate_threshold(self):
		"""A zero threshold would grant leave forever on the first credited day."""
		if flt(self.days_required) <= 0:
			frappe.throw(_("Days Required per Leave must be greater than zero."))
		if flt(self.leaves_granted) <= 0:
			frappe.throw(_("Leaves Granted must be greater than zero."))
