app_name = "frontier_hr"
app_title = "Frontier Hr"
app_publisher = "dev@frontiersoftech.com"
app_description = "HR For Frontier Softech"
app_email = "dev@frontiersoftech.com"
app_license = "mit"

# Overtime Extension drives Attendance, Overtime Slip and Salary Slip, all of
# which are hrms doctypes.
required_apps = ["frappe", "hrms"]

# ---------------------------------------------------------------------------
# Website Routes
# ---------------------------------------------------------------------------
# MyHRMS is a single page app: vue-router owns everything under /myhrms and
# draws each screen in the browser. Without this rule only /myhrms itself is a
# real page, so in-app navigation works while a refresh or a pasted link asks
# the server for a route it has never heard of and gets the website 404. The
# rule hands every path below /myhrms back to the same page and lets the
# router read the URL. hrms carries the same rule for /hrms.
website_route_rules = [
	{"from_route": "/myhrms/<path:app_path>", "to_route": "myhrms"},
]

# ---------------------------------------------------------------------------
# Document Events
# ---------------------------------------------------------------------------
doc_events = {
	"Salary Slip": {
		# before_validate, NOT before_save: Frappe runs before_validate ->
		# validate -> before_save, and SalarySlip.validate() calls
		# calculate_net_pay(). Anything written in before_save lands AFTER the
		# salary component formulas have been evaluated, so formulas would read
		# the previous save's values. Fires on both the save and the submit
		# path, so no before_submit duplicate is needed.
		"before_validate": [
			"frontier_hr.overtime_extension.overrides.salary_slip.fetch_ot_hours",
			"frontier_hr.overtime_extension.overrides.salary_slip.fetch_working_hours",
		],
	},
	# apply_deduction MUST stay after apply_buffer_logic in both lists: it
	# subtracts from the custom_base_hours that pass writes, and the base pass
	# rebuilds that field from the punches on every save.
	"Attendance": {
		# credit_paid_hours sits BETWEEN them: the buffer pass rebuilds
		# custom_base_hours from the punches, the short leave adds back the
		# hours it paid for, and the deduction then takes from what is left.
		# promote_status comes first of the two because credit_paid_hours skips
		# an Absent day, and a day the short leave covers is no longer absent.
		"before_save": [
			"frontier_hr.overtime_extension.overrides.attendance.apply_buffer_logic",
			"frontier_hr.short_leave.overrides.attendance.promote_status",
			"frontier_hr.short_leave.overrides.attendance.credit_paid_hours",
			"frontier_hr.deduction_policy.overrides.attendance.apply_deduction",
			# Again, because only now is it known whether the deduction spent
			# short leave by itself. Raising a status is idempotent.
			"frontier_hr.short_leave.overrides.attendance.promote_status",
		],
		"before_submit": [
			"frontier_hr.overtime_extension.overrides.attendance.apply_buffer_logic",
			"frontier_hr.short_leave.overrides.attendance.promote_status",
			"frontier_hr.short_leave.overrides.attendance.credit_paid_hours",
			"frontier_hr.deduction_policy.overrides.attendance.apply_deduction",
			# Again, because only now is it known whether the deduction spent
			# short leave by itself. Raising a status is idempotent.
			"frontier_hr.short_leave.overrides.attendance.promote_status",
		],
		# Leave reserved during the save is only debited once the day is final.
		# Accrual runs after the deduction so a day cannot earn credit toward a
		# leave and pay for its own lateness out of that same grant.
		"on_submit": [
			"frontier_hr.deduction_policy.overrides.attendance.post_leave_ledger",
			"frontier_hr.leave_accrual.overrides.attendance.accrue_on_submit",
		],
		"on_cancel": [
			"frontier_hr.deduction_policy.overrides.attendance.cancel_leave_ledger",
			"frontier_hr.leave_accrual.overrides.attendance.reverse_on_cancel",
		],
	},
	"Short Leave Request": {
		# Same rule as Attendance Request below: a rejected one stays on record.
		"validate": "frontier_hr.attendance_request_history.overrides.protect_rejected",
		"on_trash": "frontier_hr.attendance_request_history.overrides.block_rejected_delete",
	},
	# Approving one rewrites a submitted Attendance's status with db_set, which
	# runs no hooks -- so the day's accrual credit has to be recomputed here or
	# a Half Day promoted to Present keeps the 0.5 it earned.
	"Attendance Request": {
		# A rejected request stays a draft; keep employees from editing or
		# deleting it. See attendance_request_history/overrides.py.
		"validate": "frontier_hr.attendance_request_history.overrides.protect_rejected",
		"on_trash": "frontier_hr.attendance_request_history.overrides.block_rejected_delete",
		# Deduction before accrual, the same order the Attendance hooks use.
		"on_submit": [
			"frontier_hr.deduction_policy.overrides.attendance.resync_attendance_range",
			"frontier_hr.leave_accrual.overrides.attendance.resync_attendance_range",
		],
		"on_cancel": [
			"frontier_hr.deduction_policy.overrides.attendance.resync_attendance_range",
			"frontier_hr.leave_accrual.overrides.attendance.resync_attendance_range",
		],
	},
	# hrms flips the Attendance day to On Leave with db_set, which runs no
	# hooks — so the hours have to be recomputed from here. See the module
	# docstring in overtime_extension/overrides/leave_application.py.
	"Leave Application": {
		# Entries 2 and 3: hrms rewrites a submitted Attendance's status with
		# db_set, and cancels one with a raw docstatus update, so the deduction
		# and the accrual counter both have to be resynced from here too.
		"on_submit": [
			"frontier_hr.overtime_extension.overrides.leave_application.recompute_attendance_hours",
			"frontier_hr.deduction_policy.overrides.attendance.resync_attendance_range",
			"frontier_hr.leave_accrual.overrides.attendance.resync_attendance_range",
		],
		"on_cancel": [
			"frontier_hr.overtime_extension.overrides.leave_application.recompute_attendance_hours",
			"frontier_hr.deduction_policy.overrides.attendance.resync_attendance_range",
			"frontier_hr.leave_accrual.overrides.attendance.resync_attendance_range",
		],
		"on_update_after_submit": [
			"frontier_hr.overtime_extension.overrides.leave_application.recompute_attendance_hours",
			"frontier_hr.deduction_policy.overrides.attendance.resync_attendance_range",
			"frontier_hr.leave_accrual.overrides.attendance.resync_attendance_range",
		],
	},
	# Lunch window -> custom_lunch_break_minutes. See overrides/shift_type.py.
	"Shift Type": {
		"validate": "frontier_hr.overtime_extension.overrides.shift_type.sync_lunch_minutes",
	},
	"Overtime Slip": {
		"validate": "frontier_hr.overtime_extension.overrides.overtime_slip.validate_ot_slip",
		"on_submit": "frontier_hr.overtime_extension.overrides.overtime_slip.on_submit_ot_slip",
	},
}

# ---------------------------------------------------------------------------
# Scheduled Tasks
# ---------------------------------------------------------------------------
scheduler_events = {
	# Self-gates on Miss Punch Report Settings (enabled + send_time +
	# last_run_date), so running it every hour costs one Singles read.
	"hourly": [
		"frontier_hr.overtime_extension.tasks.run_if_due",
		# Self-gates on Attendance Digest Settings the same way: one Singles
		# read while it is off, and each schedule stamps its own last run so a
		# failure retries on the next tick instead of waiting a week.
		"frontier_hr.deduction_policy.attendance_digest.run_if_due",
	],
	# Branch-scoped replacement for hrms send_birthday_reminders (stopped in
	# after_migrate below). See birthday_reminder/tasks.py.
	"daily": [
		"frontier_hr.birthday_reminder.tasks.send_branch_birthday_reminders",
	],
	"cron": {
		# Daily 11 PM — daily threshold alert, after shifts are closed.
		"0 23 * * *": [
			"frontier_hr.overtime_extension.tasks.daily_ot_threshold_check",
		],
		# Every Monday 9 AM — weekly threshold alert.
		"0 9 * * 1": [
			"frontier_hr.overtime_extension.tasks.weekly_ot_threshold_check",
		],
		# Daily 7 AM — credit holidays and weekly offs, which never produce an
		# Attendance row and so are never seen by the submit hook.
		"0 7 * * *": [
			"frontier_hr.leave_accrual.tasks.credit_non_working_days",
		],
		# Daily 6 AM — write the shift's checkins and mark Present for employees
		# flagged exempt from attendance, before anyone looks at the day.
		"0 6 * * *": [
			"frontier_hr.vip_attendance.tasks.auto_mark_vip_attendance",
		],
		# 1st of every month at 9 AM — the task self-gates on the company's
		# fiscal-quarter boundary (Apr-Mar by default; reads Frappe FY setting).
		"0 9 1 * *": [
			"frontier_hr.overtime_extension.tasks.quarterly_ot_threshold_check",
		],
	},
}

# ---------------------------------------------------------------------------
# After Migrate
# ---------------------------------------------------------------------------
# These pin the Custom Field layout (insert_after, idx, creation tie-breaker,
# depends_on, precision) on the four doctypes this app extends. They run on
# after_migrate rather than from patches.txt on purpose: fixture import happens
# during every migrate and resets those columns, and a patches.txt entry would
# run once and then never again. All four are idempotent.
# Module Defs must exist BEFORE the doctypes sync, not after: DocType.module is
# a Link to Module Def, so a module added after the app was installed would see
# every one of its doctypes fail while its custom fields installed normally.
before_migrate = ["frontier_hr.install.ensure_module_defs"]

after_migrate = [
	"frontier_hr.patches.fix_overtime_type_field_order.execute",
	"frontier_hr.patches.fix_shift_type_field_order.execute",
	"frontier_hr.patches.fix_attendance_field_order.execute",
	"frontier_hr.patches.fix_salary_slip_field_order.execute",
	"frontier_hr.birthday_reminder.tasks.stop_hrms_birthday_job",
	# Level-1 perms for the Employee accrual policy field. Must run after the
	# fixtures install that field, so after_migrate rather than before.
	"frontier_hr.install.ensure_accrual_permlevel_perms",
	# shift_type Link -> shift_types table. Idempotent; see install.py.
	"frontier_hr.install.fold_policy_shift_types",
	# A migrate leaves an existing Workspace's is_hidden and roles alone; see
	# install.py.
	"frontier_hr.install.sync_app_workspaces",
	# Warns when MyHRMS was vendored from a different hrms than the one now
	# installed. Warning only; see install.py and frontend/VENDORING.md.
	"frontier_hr.install.warn_on_hrms_drift",
	# Keeps the HR dashboard blocks' code in step with the app.
	"frontier_hr.hr_dashboard.sync_blocks",
]

# ---------------------------------------------------------------------------
# Client Scripts
# ---------------------------------------------------------------------------
doctype_js = {
	"Overtime Slip": "overtime_extension/client_scripts/overtime_slip.js",
	# Additive to hrms core's shift_type.js — adds the "Fix Delayed Sync
	# Attendance" button. Server side is whitelisted methods only, no hooks.
	"Shift Type": "delayed_attendance_fix/client_scripts/shift_type.js",
	# Defaults the employee to whoever is filing, and shows the quota left.
	"Short Leave Request": "short_leave/client_scripts/short_leave_request.js",
	# HR-only table of the employee's last 5 requests.
	"Attendance Request": "attendance_request_history/client_scripts/attendance_request.js",
}

# ---------------------------------------------------------------------------
# Class Overrides
# ---------------------------------------------------------------------------
override_doctype_class = {
	# Nearest-shift pick and automatic Log Type, off unless HR Settings enables it.
	"Employee Checkin": "frontier_hr.multi_shift_checkin.employee_checkin_class.CustomEmployeeCheckin",
	"Overtime Slip": "frontier_hr.overtime_extension.overrides.overtime_slip_class.CustomOvertimeSlip",
	# Populates the hours/basis fields on the pre-save preview path, where
	# before_validate never runs — see the salary_slip_class docstring.
	"Salary Slip": "frontier_hr.overtime_extension.overrides.salary_slip_class.CustomSalarySlip",
	"Salary Structure Assignment": "frontier_hr.overtime_extension.overrides.salary_structure_assignment.CustomSalaryStructureAssignment",
}

# ---------------------------------------------------------------------------
# Fixtures
# Custom Fields exported so they install automatically on bench migrate.
# The OT Slip Batch / Miss Punch / OT Alert Recipient doctypes ship in-app
# under overtime_extension/doctype and need no fixture.
# ---------------------------------------------------------------------------
fixtures = [
	{
		"doctype": "Custom Field",
		"filters": [
			[
				"dt",
				"in",
				["Overtime Type", "Shift Type", "Attendance", "Overtime Slip", "Salary Slip", "HR Settings"],
			],
			[
				"fieldname",
				"in",
				[
					# Overtime Type — buffers, caps, alert recipients
					"ot_buffer_section",
					"pre_shift_buffer_minutes",
					"ot_buffer_col_break",
					"post_shift_buffer_minutes",
					"ot_limits_section",
					"weekly_max_ot_hours",
					"ot_limits_col_break",
					"quarterly_max_ot_hours",
					"ot_alerts_section",
					"alert_threshold_percent",
					"alert_recipients",
					# Shift Type — OT rules and payroll basis
					"custom_ot_rules_section",
					"custom_lunch_break_minutes",
					"custom_lunch_start",
					"custom_lunch_end",
					"custom_ot_rules_col_break",
					"custom_ot_qualifying_hours",
					"custom_apply_ot_buffers",
					"custom_cap_base_at_shift_hours",
					"custom_payroll_section",
					"custom_payroll_basis",
					"custom_payroll_col_break",
					"custom_pay_hours_when_absent",
					# Attendance — computed OT and base hours
					"custom_att_ot_section",
					"custom_att_ot_col1",
					"custom_early_ot_minutes",
					"custom_att_ot_col2",
					"custom_late_ot_minutes",
					"custom_total_ot_hours",
					"custom_ot_status",
					"custom_att_hours_section",
					"custom_base_hours",
					# Overtime Slip — actual vs payable after caps
					"custom_actual_ot_hours",
					"custom_payable_ot_hours",
					# Salary Slip — OT and hours-basis inputs to the formulas
					"custom_ot_section",
					"custom_ot_col_break",
					"custom_actual_ot_hours",
					"custom_payable_ot_hours",
					"custom_standard_multiplier",
					"custom_hours_section",
					"custom_hours_col_break",
					"custom_total_working_hours",
					"custom_regular_working_hours",
					"custom_holiday_hours",
					"custom_standard_day_hours",
					"custom_standard_month_hours",
					"custom_payroll_basis",
					# HR Settings — branch-wise birthday toggle (birthday_reminder/)
					"custom_branch_wise_birthday_reminders",
					# HR Settings — nearest-shift pick on check-in (multi_shift_checkin/)
					"custom_pick_nearest_shift",
					# Attendance — late coming / early out deduction (deduction_policy/)
					"custom_deduction_section",
					"custom_deduction_policy",
					"custom_late_coming_raw_minutes",
					"custom_late_coming_minutes",
					"custom_early_out_raw_minutes",
					"custom_early_out_minutes",
					"custom_deduction_col_break",
					"custom_deduction_minutes",
					"custom_deduction_report_only",
					"custom_deducted_leave_days",
					"custom_deducted_hours",
					"custom_deduction_breakup",
					# Attendance — hours covered by a short leave (short_leave/)
					"custom_short_leave_hours",
					# Employee — exempt from punching (vip_attendance/)
					"custom_exempt_from_attendance",
					# Attendance / Employee — leave accrual (leave_accrual/)
					"custom_accrual_credit_days",
					"custom_attendance_accrual_section",
					"custom_attendance_credit_days",
					"custom_attendance_credit_period",
					"custom_attendance_credit_upto",
					"custom_accrual_col_break",
					"custom_attendance_leaves_earned",
					"custom_attendance_accrual_policy",
				],
			],
		],
	},
]
