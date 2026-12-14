// Recalculate: the deduction figures live on the Attendance row, so a change
// here or to the Shift Type grace only reaches days judged after it.
frappe.ui.form.on("Late Coming and Early Out Deduction Policy", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Recalculate Attendance"), () => ask(frm));
	},
});

function ask(frm) {
	frappe.prompt(
		[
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
				default: frappe.datetime.get_today(),
			},
		],
		(values) => run(frm, values),
		__("Recalculate Attendance"),
		__("Recalculate")
	);
}

function run(frm, values) {
	frm.call({
		method: "recalculate_attendance",
		args: values,
		freeze: true,
		freeze_message: __("Queueing…"),
	}).then((r) => {
		if (!r || !r.message) return;
		frappe.msgprint({
			title: __("Recalculate Queued"),
			indicator: "blue",
			message: __("{0} days queued. The figures change as the job runs.", [
				r.message.queued,
			]),
		});
	});
}
