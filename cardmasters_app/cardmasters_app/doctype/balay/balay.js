// Copyright (c) 2026, Shan Torrejos and contributors
// For license information, please see license.txt

function update_balay_allocation(frm) {
	if (frm.doc.docstatus !== 0) return;
	const quantity_precision = frm.doc.__onload?.quantity_precision ??
		(cint(frappe.sys_defaults.float_precision) || 3);
	const scale = 10 ** quantity_precision;
	const units = (value) => Math.round(flt(value) * scale);
	const rows = frm.doc.work_orders || [];
	const quantities = rows.map((row) => Math.max(0, units(row.net_print_qty)));
	const total = quantities.reduce((sum, qty) => sum + qty, 0);
	const allowance = units(frm.doc.planned_balay_qty) - total;
	// Integer arithmetic keeps proportional rounding identical to the server.
	const allocations = quantities.map((qty) => total > 0 && allowance >= 0 ?
		Number(BigInt(allowance) * BigInt(qty) / BigInt(total)) : 0);
	if (total > 0 && allowance >= 0) {
		let remaining = allowance - allocations.reduce((sum, qty) => sum + qty, 0);
		const order = quantities.map((qty, index) => ({
			index,
			remainder: BigInt(allowance) * BigInt(qty) % BigInt(total),
		})).sort((a, b) => a.remainder === b.remainder ? a.index - b.index :
			(a.remainder > b.remainder ? -1 : 1));
		for (const entry of order) {
			if (remaining <= 0) break;
			allocations[entry.index] += 1;
			remaining -= 1;
		}
	}
	frm.doc.net_print_qty = total / scale;
	frm.doc.allowance_qty = allowance / scale;
	rows.forEach((row, index) => {
		row.allowance_share_pct = total > 0 ? flt(quantities[index] / total * 100, 6) : 0;
		row.allocated_allowance_qty = allocations[index] / scale;
		row.balay_qty = (quantities[index] + allocations[index]) / scale;
	});
	frm.refresh_field("net_print_qty");
	frm.refresh_field("allowance_qty");
	frm.refresh_field("work_orders");
}

frappe.ui.form.on("Balay", {
	setup(frm) {
		frm.ignore_doctypes_on_cancel_all = [...(frm.ignore_doctypes_on_cancel_all || []), "Stock Entry"];
		frm.set_query("item", () => ({ filters: { is_stock_item: 1, disabled: 0 } }));
		for (const field of ["source_warehouse", "wip_warehouse"]) {
			frm.set_query(field, () => ({ filters: { company: frm.doc.company, is_group: 0, disabled: 0 } }));
		}
		frm.set_query("work_order", "work_orders", () => ({ filters: {
			company: frm.doc.company, docstatus: 1, status: ["not in", ["Closed", "Stopped", "Cancelled"]],
		} }));
	},
	onload(frm) {
		if (frm.is_new() && !frm.doc.company) {
			frm.set_value("company", frappe.defaults.get_user_default("Company"));
		}
	},
	refresh(frm) {
		update_balay_allocation(frm);
		if (frm.doc.docstatus === 1 && frm.perm[0]?.write && frm.perm[0]?.cancel && frm.perm[0]?.submit) {
			frm.add_custom_button(__("Update Details"), async () => {
				await frm.reload_doc();
				if (frm.doc.docstatus === 1) show_balay_update(frm);
			});
		}
		if (!frm.is_new() && frm.doc.docstatus !== 0) {
			frm.add_custom_button(__("Material Transfers"), () => {
				frappe.set_route("List", "Stock Entry", { custom_balay: frm.doc.name });
			});
		}
	},
	planned_balay_qty: update_balay_allocation,
	validate: update_balay_allocation,
});

frappe.ui.form.on("Balay Work Order", {
	net_print_qty: update_balay_allocation,
	work_orders_add: update_balay_allocation,
	work_orders_remove: update_balay_allocation,
});

function show_balay_update(frm) {
	const { name, modified, work_orders, planned_balay_qty, __onload } = frm.doc;
	const precision = __onload.quantity_precision;
	const scale = 10 ** precision;
	const units = value => Math.round(flt(value) * scale);
	const blocked = new Set(__onload.manufactured_orders || []);
	const groups = new Map();
	for (const row of work_orders) {
		if (!groups.has(row.work_order)) groups.set(row.work_order, []);
		groups.get(row.work_order).push(row);
	}

	const selected = new Set();
	const controls = new Map();
	const dialog = new frappe.ui.Dialog({
		title: __("Update Details"), size: "large", primary_action_label: __("Update"),
		fields: [
			{ fieldname: "total", label: __("Total Balay Quantity"), fieldtype: "Float",
				default: planned_balay_qty, precision, reqd: 1 },
			{ fieldname: "orders", fieldtype: "HTML" },
		],
		async primary_action() {
			const { quantities, reason, total } = refresh();
			if (reason) return;
			await frappe.call({
				method: "cardmasters_app.cardmasters_app.doctype.balay.balay.update_details",
				args: { name, modified, total_qty: total, quantities },
				freeze: true,
			});
			dialog.hide();
			await frm.reload_doc();
		},
	});

	const $panel = dialog.fields_dict.orders.$wrapper;
	const $table = $('<table class="table table-sm align-middle mb-2">')
		.appendTo($('<div class="table-responsive">').appendTo($panel));
	const $head = $("<tr>").appendTo($("<thead>").appendTo($table));
	for (const label of ["Work Order", "Net Material Quantity", "Maximum Net", "Adjustment"]) {
		$('<th scope="col">').text(__(label)).appendTo($head);
	}
	const $body = $("<tbody>").appendTo($table);
	const $message = $('<div role="status" aria-live="polite" class="small">').appendTo($panel);
	for (const [order, rows] of groups) {
		const locked = blocked.has(order);
		for (const [index, row] of rows.entries()) {
			const $tr = $("<tr>").appendTo($body);
			const label = rows.length > 1 ? __("{0}, row {1}", [order, row.idx]) : order;
			$('<th scope="row" class="align-middle">').text(label).appendTo($tr);
			const $input = $('<input type="number" class="form-control input-sm">')
				.attr({ "aria-label": __("Net material quantity for {0}", [label]), step: 1 / scale, min: 1 / scale })
				.val(row.net_print_qty).prop("disabled", true).on("input", refresh)
				.appendTo($("<td>").appendTo($tr));
			const $max = $('<td class="align-middle">').text("—").appendTo($tr);
			controls.set(row.name, { $input, $max, label });
			if (index > 0) continue;
			const $action = $('<td class="align-middle">').attr("rowspan", rows.length).appendTo($tr);
			if (locked) {
				$action.text(__("Locked by Manufacture entry"));
				continue;
			}
			const $button = $('<button type="button" class="btn btn-default btn-xs">')
				.text(__("Adjust")).attr("aria-label", __("Adjust {0}", [order])).appendTo($action);
			$button.on("click", () => {
				const editing = !selected.has(order);
				if (editing) selected.add(order);
				else selected.delete(order);
				$button.text(editing ? __("Undo") : __("Adjust")).attr("aria-label",
					editing ? __("Undo adjustment for {0}", [order]) : __("Adjust {0}", [order]));
				for (const item of rows) {
					const { $input } = controls.get(item.name);
					$input.prop("disabled", !editing);
					if (!editing) $input.val(item.net_print_qty).removeAttr("aria-invalid");
				}
				if (editing) controls.get(rows[0].name).$input.trigger("focus");
				refresh();
			});
		}
	}

	function refresh() {
		const total = dialog.get_value("total");
		const quantities = {};
		let remaining = units(total);
		let reserved = 0;
		let invalidRow;
		for (const row of work_orders) {
			if (selected.has(row.work_order)) {
				const { $input, label } = controls.get(row.name);
				const qty = $input[0].valueAsNumber;
				const valid = Number.isFinite(qty) && units(qty) > 0;
				$input.attr("aria-invalid", String(!valid));
				if (!valid && !invalidRow) invalidRow = label;
				quantities[row.name] = qty;
				remaining -= valid ? units(qty) : 0;
			} else {
				reserved += units(row.balay_qty);
			}
		}
		remaining -= reserved;
		const validTotal = Number.isFinite(total) && units(total) > 0;
		for (const row of work_orders) {
			const { $max } = controls.get(row.name);
			const showMax = selected.has(row.work_order) && validTotal && !invalidRow;
			$max.text(showMax ? Math.max(0, remaining + units(quantities[row.name])) / scale : "—");
		}
		let reason = "";
		if ([...groups.keys()].every(order => blocked.has(order))) {
			reason = __("Every Work Order has a draft or submitted Manufacture entry.");
		} else if (!validTotal) {
			reason = __("Enter a total Balay quantity greater than zero.");
		} else if (!selected.size) {
			reason = __("Choose Adjust beside at least one Work Order.");
		} else if (invalidRow) {
			reason = __("Enter a positive net material quantity for {0}.", [invalidRow]);
		} else if (units(total) < reserved + Object.keys(quantities).length) {
			reason = __("Unselected Work Orders already use {0}. Increase the total or adjust another eligible Work Order to leave material for the selected rows.", [reserved / scale]);
		} else if (remaining < 0) {
			reason = __("The quantities exceed the Balay total by {0}. Reduce the selected net quantities or increase the total.", [-remaining / scale]);
		}
		const message = reason ? __("Update blocked. {0}", [reason])
			: __("Allowance for the selected Work Orders: {0}", [remaining / scale]);
		if ($message.text() !== message) $message.text(message);
		$message.toggleClass("text-danger", Boolean(reason));
		dialog.get_primary_btn().prop("disabled", Boolean(reason));
		return { reason, quantities, total };
	}
	dialog.fields_dict.total.$input.on("input change", refresh);
	dialog.show();
	refresh();
}
