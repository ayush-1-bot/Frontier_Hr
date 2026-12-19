"""Attendance Requests | Leave Applications, and Absent Today, on Shift & Attendance.

Runs after add_attendance_request_workflow: the attendance cards count by
workflow_state. See frontier_hr/hr_dashboard.py.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
