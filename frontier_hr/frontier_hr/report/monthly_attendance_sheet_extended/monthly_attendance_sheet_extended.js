// Copyright (c) 2026, Frontier Softech
// For license information, please see license.txt

const STATUS_COLOURS = { P: "green", WFH: "green", A: "red", "HD/P": "#914EE3", "HD/A": "orange" };
const LEAVE_COLOURS = { Paid: "#318AD8", "Partly Paid": "orange", Unpaid: "red" };
const TODAY = frappe.datetime.get_today();
const THIS_YEAR = TODAY.split("-")[0];

frappe.query_reports["Monthly Attendance Sheet Extended"] = {
	filters: [
		{
			fieldname: "filter_based_on",
			label: __("Filter Based On"),
			fieldtype: "Select",
			options: ["Month", "Date Range"],
			default: "Month",
			reqd: 1,
		},
		{
			fieldname: "month",
			label: __("Month"),
			fieldtype: "Select",
			options: [
				{ value: 1, label: __("Jan") },
				{ value: 2, label: __("Feb") },
				{ value: 3, label: __("Mar") },
				{ value: 4, label: __("Apr") },
				{ value: 5, label: __("May") },
				{ value: 6, label: __("June") },
				{ value: 7, label: __("July") },
				{ value: 8, label: __("Aug") },
				{ value: 9, label: __("Sep") },
				{ value: 10, label: __("Oct") },
				{ value: 11, label: __("Nov") },
				{ value: 12, label: __("Dec") },
			],
			default: cint(TODAY.split("-")[1]),
			depends_on: "eval:doc.filter_based_on == 'Month'",
		},
		{
			fieldname: "year",
			label: __("Year"),
			fieldtype: "Select",
			options: [THIS_YEAR],
			default: THIS_YEAR,
			depends_on: "eval:doc.filter_based_on == 'Month'",
		},
		{
			fieldname: "start_date",
			label: __("Start Date"),
			fieldtype: "Date",
			default: frappe.datetime.month_start(),
			depends_on: "eval:doc.filter_based_on == 'Date Range'",
		},
		{
			fieldname: "end_date",
			label: __("End Date"),
			fieldtype: "Date",
			default: frappe.datetime.month_end(),
			depends_on: "eval:doc.filter_based_on == 'Date Range'",
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
			get_query: in_company,
		},
		{ fieldname: "branch", label: __("Branch"), fieldtype: "Link", options: "Branch" },
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
			get_query: in_company,
		},
		{
			fieldname: "employment_type",
			label: __("Employment Type"),
			fieldtype: "Link",
			options: "Employment Type",
		},
		{
			fieldname: "status",
			label: __("Employee Status"),
			fieldtype: "Select",
			options: ["", "Active", "Inactive", "Suspended", "Left"],
			default: "Active",
		},
		{
			fieldname: "group_by",
			label: __("Group By"),
			fieldtype: "Select",
			options: ["", "Branch", "Grade", "Department", "Designation"],
		},
		{
			fieldname: "include_company_descendants",
			label: __("Include Company Descendants"),
			fieldtype: "Check",
			default: 1,
		},
		{
			fieldname: "summarized_view",
			label: __("Summarized View"),
			fieldtype: "Check",
			default: 0,
		},
	],

	onload() {
		return frappe.call({
			method: "hrms.hr.report.monthly_attendance_sheet.monthly_attendance_sheet.get_attendance_years",
			callback({ message }) {
				const filter = frappe.query_report.get_filter("year");
				const years = (message || "").split("\n").filter(Boolean);
				// This year stays the default: leave booked ahead puts next year first.
				filter.df.options = [...new Set([THIS_YEAR, ...years])].sort().reverse();
				filter.refresh();
			},
		});
	},

	formatter(value, row, column, data, default_formatter) {
		const cell = default_formatter(value, row, column, data);
		if (!value || !/^\d{2}-\d{2}-\d{4}$/.test(column.fieldname)) return cell;

		const leave_kind = data?.leave_kinds?.[column.fieldname];
		const colour = LEAVE_COLOURS[leave_kind] || STATUS_COLOURS[value] || "#878787";
		return `<span style="color:${colour}${
			leave_kind ? ";font-weight:600" : ""
		}">${cell}</span>`;
	},
};

function in_company() {
	return { filters: { company: frappe.query_report.get_filter_value("company") } };
}
