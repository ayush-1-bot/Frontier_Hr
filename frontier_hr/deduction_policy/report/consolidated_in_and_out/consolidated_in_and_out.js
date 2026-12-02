// Copyright (c) 2026, Frontier Softech
// For license information, please see license.txt

frappe.query_reports["Consolidated In and Out"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			reqd: 1,
			default: frappe.datetime.month_start(),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			reqd: 1,
			default: frappe.datetime.month_end(),
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
			get_query: () => ({ filters: { status: "Active" } }),
		},
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
		},
		{
			fieldname: "branch",
			label: __("Branch"),
			fieldtype: "Link",
			options: "Branch",
		},
		{
			fieldname: "shift",
			label: __("Shift"),
			fieldtype: "Link",
			options: "Shift Type",
		},
		{
			// The Attendance save records the figures both before and after the
			// grace period, so this picks a stored column rather than changing
			// any arithmetic.
			fieldname: "consider_grace_period",
			label: __("Consider Grace Period"),
			fieldtype: "Check",
			default: 1,
		},
		{
			// Off by default: short leave already taken is a real absence, and
			// counting it as time given back is a decision, not a default.
			fieldname: "include_short_leave",
			label: __("Apply Short Leave"),
			fieldtype: "Check",
			default: 0,
		},
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);

		// A day that could not be measured is worth looking at, not hiding.
		if (column.fieldname === "skipped_days" && data && data.skipped_days) {
			value = `<span style="color:var(--orange-600)">${value}</span>`;
		}
		if (column.fieldname === "net_late_display" && data && data.net_late) {
			value = `<span style="color:var(--red-600)">${value}</span>`;
		}
		return value;
	},
};
