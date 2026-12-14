# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

from itertools import pairwise

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate


class LateComingandEarlyOutDeductionPolicy(Document):
	def validate(self):
		self.adopt_superseded_shift()
		self.validate_slabs()
		self.validate_priority()

	def adopt_superseded_shift(self):
		"""Carry the first row of the old multi-shift table into the Link.

		This policy pins one shift again. A policy saved before that still has
		its table, so the first row becomes the Link and the rest are left in
		place rather than deleted -- a second policy is how you cover them.
		"""
		if self.shift_type or not self.get("shift_types"):
			return
		self.shift_type = self.shift_types[0].shift_type

	@frappe.whitelist(methods=["POST"])
	def recalculate_attendance(self, from_date: str, to_date: str) -> dict:
		"""Push the current rule over Attendance already judged in this range.

		Needed because the figures are stored on the row: a day saved under the
		old grace keeps the old numbers, so the report and the digest keep
		showing them until the day is judged again.
		"""
		self.check_permission("write")

		from_date, to_date = getdate(from_date), getdate(to_date)
		if from_date > to_date:
			frappe.throw(_("From Date must not be after To Date."))

		filters = {"docstatus": 1, "attendance_date": ["between", [from_date, to_date]]}
		if self.company:
			filters["company"] = self.company
		if self.shift_type:
			filters["shift"] = self.shift_type

		names = [
			row.name
			for row in frappe.get_all(
				"Attendance", filters=filters, fields=["name"], order_by="attendance_date"
			)
		]
		if not names:
			frappe.throw(_("No submitted Attendance in that range."))

		frappe.enqueue(
			"frontier_hr.deduction_policy.overrides.attendance.recalculate_days",
			queue="long",
			timeout=3600,
			names=names,
		)
		return {"queued": len(names)}

	def validate_slabs(self):
		"""Reject overlapping or reversed ranges: they would make the deduction
		depend on row order rather than on how late the employee was."""
		# Ignored when the deduction is the actual minutes, so a stale table left
		# from the other mode must not block the save.
		if self.deduction_basis == "Actual Late Minutes":
			return

		for row in self.deduction_slabs:
			if row.to_minutes and row.to_minutes < row.from_minutes:
				frappe.throw(
					_("Row #{0}: To (Minutes) must not be less than From (Minutes).").format(row.idx)
				)

		for scope in ("Late Coming", "Early Out"):
			# A "Both" row competes with the specific rows of either kind, so it
			# is checked inside each scope rather than as a third group.
			rows = [r for r in self.deduction_slabs if r.applies_to in (scope, "Both")]
			rows.sort(key=lambda r: r.from_minutes)
			for earlier, later in pairwise(rows):
				# to_minutes 0 means "no upper bound", so nothing may follow it.
				if not earlier.to_minutes or later.from_minutes <= earlier.to_minutes:
					frappe.throw(
						_("Rows #{0} and #{1} overlap for {2}. Ranges must not overlap.").format(
							earlier.idx, later.idx, _(scope)
						)
					)

	def validate_priority(self):
		"""A leave row with a zero conversion rate would consume balance without
		covering any minutes, looping the deduction walk on a row that can never
		be exhausted."""
		for row in self.deduction_priority:
			if row.source != "Leave":
				continue
			if flt(row.hours_per_unit) <= 0 or flt(row.days_per_unit) <= 0:
				frappe.throw(
					_(
						"Row #{0}: Hours per Unit and Leave Days per Unit must both be greater than zero."
					).format(row.idx)
				)

		# Two rows would each read a balance that excludes only the Attendance
		# row, not the earlier row, so the same short leave would be spent twice.
		if len([r for r in self.deduction_priority if r.source == "Short Leave"]) > 1:
			frappe.throw(_("Only one Short Leave row is allowed — it spends a single quota."))

		working_hours_rows = [r for r in self.deduction_priority if r.source == "Working Hours"]
		if len(working_hours_rows) > 1:
			frappe.throw(_("Only one Working Hours row is allowed — it always absorbs the remainder."))
		if working_hours_rows and working_hours_rows[0].idx != len(self.deduction_priority):
			frappe.throw(_("The Working Hours row must be last: no row after it can ever be reached."))
