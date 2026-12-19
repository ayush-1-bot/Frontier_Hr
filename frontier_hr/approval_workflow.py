"""A Pending / Approved / Rejected approval workflow for a submittable doctype.

Approving submits; rejecting leaves the document a draft in a final Rejected
state (submitting would run on_submit and grant what was refused); an
approval HR reverses later goes to Cancelled. Used for Attendance Request and
Short Leave Request, neither of which has a reject of its own.

Saving the Workflow creates the hidden `workflow_state` field and stamps
existing documents: drafts -> Pending, submitted -> Approved, cancelled ->
Cancelled (old cancellations cannot be told apart from rejections, so they are
not guessed at).

Called from patches, not fixtures, so HR can change a workflow later without
the next migrate putting it back.
"""

import frappe

APPROVERS = ("HR Manager", "HR User")


def create_approval_workflow(doctype, workflow_name):
	if frappe.db.exists("Workflow", workflow_name):
		return

	for name, style in (("Pending", "Warning"), ("Approved", "Success"), ("Rejected", "Danger"), ("Cancelled", "Inverse")):
		if not frappe.db.exists("Workflow State", name):
			frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": name, "style": style}).insert()
	for action in ("Approve", "Reject", "Cancel"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert()

	# Order matters: the first state of each docstatus is the one existing
	# documents are stamped with, and states[0] is where new ones start.
	states = [
		("Pending", 0, "Employee"),
		("Pending", 0, "HR User"),
		("Pending", 0, "HR Manager"),
		("Approved", 1, "HR Manager"),
		("Rejected", 0, "HR Manager"),
		("Cancelled", 2, "HR Manager"),
	]
	transitions = [
		(state, action, next_state, role)
		for state, action, next_state in (
			("Pending", "Approve", "Approved"),
			("Pending", "Reject", "Rejected"),
			("Approved", "Cancel", "Cancelled"),
		)
		for role in APPROVERS
	]

	frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": workflow_name,
			"document_type": doctype,
			"workflow_state_field": "workflow_state",
			"is_active": 1,
			"send_email_alert": 0,
			"states": [{"state": s, "doc_status": str(d), "allow_edit": r} for s, d, r in states],
			"transitions": [
				{
					"state": s,
					"action": a,
					"next_state": n,
					"allowed": r,
					# HR cannot approve a request they raised themselves.
					"allow_self_approval": 0,
				}
				for s, a, n, r in transitions
			],
		}
	).insert()
