// Recalculate: the deduction figures live on the Attendance row, so a change
// here or to the Shift Type grace only reaches days judged after it.
frappe.ui.form.on("Late Coming and Early Out Deduction Policy", {
	refresh(frm) {
		show_shift_grace(frm);
		if (frm.is_new()) return;
		frm.add_custom_button(__("Recalculate Attendance"), () => ask(frm));
	},

	shift_type(frm) {
		show_shift_grace(frm);
	},
});

// The two grace fields only display what the Shift Type holds; the deduction
// reads the shift itself. Shown here rather than fetched, so the form can tell
// the truth about a shift whose marking switch is off: the minutes are on the
// record, but nothing applies them.
function show_shift_grace(frm) {
	const put = (late, early) => {
		frm.doc.late_grace_minutes = late;
		frm.doc.early_grace_minutes = early;
		frm.refresh_field("late_grace_minutes");
		frm.refresh_field("early_grace_minutes");
	};

	if (!frm.doc.shift_type) {
		put(0, 0);
		return;
	}

	frappe.db
		.get_value("Shift Type", frm.doc.shift_type, [
			"enable_late_entry_marking",
			"late_entry_grace_period",
			"enable_early_exit_marking",
			"early_exit_grace_period",
		])
		.then((r) => {
			const s = (r && r.message) || {};
			put(
				s.enable_late_entry_marking ? s.late_entry_grace_period || 0 : 0,
				s.enable_early_exit_marking ? s.early_exit_grace_period || 0 : 0
			);
		});
}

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
