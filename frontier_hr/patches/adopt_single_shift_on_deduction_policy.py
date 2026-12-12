import frappe

DOCTYPE = "Late Coming and Early Out Deduction Policy"


def execute():
	"""Give each deduction policy back a single Shift Type.

	The first shift of the superseded table becomes the Link. The rest stay in
	the table rather than being deleted, and are named in the log, because a
	policy that covered two shifts now needs a second policy to keep covering
	the other one.
	"""
	if not frappe.db.table_exists(DOCTYPE):
		return

	rows = frappe.get_all(
		"Attendance Policy Shift",
		filters={"parenttype": DOCTYPE, "parentfield": "shift_types"},
		fields=["parent", "shift_type"],
		order_by="parent asc, idx asc",
	)

	pinned = {}
	for row in rows:
		pinned.setdefault(row.parent, []).append(row.shift_type)

	logger = frappe.logger("frontier_hr")
	for policy, shifts in pinned.items():
		# Idempotent: a policy that already names a shift is left alone.
		if frappe.db.get_value(DOCTYPE, policy, "shift_type"):
			continue
		frappe.db.set_value(DOCTYPE, policy, "shift_type", shifts[0], update_modified=False)
		if len(shifts) > 1:
			logger.info(
				f"{DOCTYPE} {policy}: kept shift {shifts[0]}, "
				f"no longer applies to {', '.join(shifts[1:])}"
			)
