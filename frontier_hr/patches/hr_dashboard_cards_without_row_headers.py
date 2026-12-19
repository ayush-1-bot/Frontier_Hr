"""Rebuild HR's dashboard: the Birthdays / Short Leave row loses its section
headers, its cards carry their own titles. See frontier_hr/hr_dashboard.py.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
