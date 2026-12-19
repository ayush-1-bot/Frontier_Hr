"""Rebuild HR's dashboard: Attendance Requests and Leave Applications become
one card each, title and counts inside, instead of a header and Number Cards
above a list. See frontier_hr/hr_dashboard.py.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
