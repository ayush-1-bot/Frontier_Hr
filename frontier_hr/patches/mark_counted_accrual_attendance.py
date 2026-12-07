"""Tick Attendance.custom_accrual_counted on days the engine already judged.

The flag is new; the accrual it records is not. Without this, the first Sync
Counter run would re-offer every historical day. Re-crediting is harmless - the
engine is delta-based, so a day whose credit already matches moves the counter
by zero - but it would walk tens of thousands of rows and report them as work
done, which reads like a bug.

Only rows carrying credit are ticked. A row at 0 is genuinely ambiguous (never
judged, or judged and worth nothing), and guessing it ticked would hide a day
that really does still owe credit. Those stay unticked and the first sync
settles them once, at a cost of zero counter movement.

Idempotent: a second run finds nothing left with credit and no tick.
"""

import frappe


def execute():
	if not frappe.db.has_column("Attendance", "custom_accrual_counted"):
		# Fixtures sync after patches on a first migrate, so the column may not
		# exist yet. The next migrate picks it up; until then every row is
		# unticked, which is the safe direction.
		return

	attendance = frappe.qb.DocType("Attendance")
	(
		frappe.qb.update(attendance)
		.set(attendance.custom_accrual_counted, 1)
		.where(
			(attendance.custom_accrual_credit_days > 0)
			& (attendance.custom_accrual_counted.isnull() | (attendance.custom_accrual_counted == 0))
		)
	).run()
