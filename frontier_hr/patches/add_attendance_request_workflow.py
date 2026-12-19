"""Give Attendance Request a real Pending / Approved / Rejected status.

hrms has no reject on Attendance Request: approving is submitting, and the
only other way out is cancelling -- which an employee withdrawing and HR
reversing an approval also do. So "rejected" could not be told apart from
anything else, and the previous-requests table HR reviews from
(attendance_request_history/) would have guessed.

See frontier_hr/approval_workflow.py for the states and transitions.
"""

from frontier_hr.approval_workflow import create_approval_workflow


def execute():
	create_approval_workflow("Attendance Request", "Attendance Request Approval")
