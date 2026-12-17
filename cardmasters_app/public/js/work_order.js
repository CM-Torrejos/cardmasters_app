frappe.ui.form.on('Work Order', {
	setup: function(frm) {
		filter_work_order_make_buttons(frm);

		// Cache the original button builder
		const original_add_button = frm.add_custom_button.bind(frm);

		// Gate standard Work Order buttons and rename allowed material transfer action.
		frm.add_custom_button = function(label, action, group) {
			if (is_work_order_button(label, 'Create Pick List')) {
				return $();
			}

			if (is_work_order_button_group(group, 'Status') && !has_work_order_status_action_permissions(frm)) {
				return $();
			}

			if (
				is_work_order_button(label, 'Create Job Card') &&
				(!frappe.model.can_create('Job Card') || cardmasters_job_cards_disabled())
			) {
				return $();
			}

			if (is_work_order_button(label, 'Start')) {
				if (!frm.has_perm('read') || !frappe.model.can_create('Stock Entry')) {
					return $();
				}

				let $btn = original_add_button(__('Withdraw'), action, group);
				$btn.removeClass('btn-default').addClass('btn-primary');
				return $btn;
			}

			// Build all other buttons normally
			return original_add_button(label, action, group);
		};
	},

	onload: function(frm) {
		cardmasters.utils.setup_update_details_history(frm);
		autofill_work_order_batch_source_fields(frm);
	},

	refresh: function(frm) {
		cardmasters.production.refresh(frm);
		const invalid_statuses = ['On Hold', 'Cancelled', 'Closed'];
		filter_work_order_make_buttons(frm);
		autofill_work_order_batch_source_fields(frm);

		setTimeout(() => {
			if(frm.custom_buttons['Withdraw']) {
				frm.change_custom_button_type('Withdraw', null, 'primary');
				
				let $btn = frm.page.get_custom_button('Withdraw');
				if($btn) {
					$btn.text(__('Withdraw'));
				}
			}
		}, 15);
		
		// function set_custom_pill(doc) {
		// 	$('span.custom-state-pill').remove();
		// 	const state = frm.doc.workflow_state; // ← rename if needed
		// 	if (!state) {
		// 		console.log('[your_app] no workflow_state, skipping');
		// 		return;
		// 	}
		// 	console.log('[your_app] custom workflow state:', state);
			
		// 	// Map state → Frappe colour class
		// 	const colorMap = {
		// 		'Claiming':			'light-blue',
		// 		'Pending':			'yellow',
		// 		'Artist':				'blue',
		// 		'Production':			'orange',
		// 		'Claimed':			'green',
		// 		'Rejected':			'red',
		// 		// …etc
		// 	};
		// 	const color = colorMap[state] || 'gray';
		// 	console.log('[your_app] using colour:', color);
			
		// 	// Build pill using the *exact* same core classes
		// 	const $pill = $('<span>')
		// 	.addClass(`indicator-pill no-indicator-dot whitespace-nowrap custom-state-pill ${color}`)
		// 	.text(state);
			
		// 	const $native = $('span.indicator-pill.no-indicator-dot.whitespace-nowrap').first();
		// 	console.log('[your_app] native pills found:', $('span.indicator-pill.no-indicator-dot.whitespace-nowrap').length);
			
		// 	if ($native.length) {
		// 		$native.after($pill);
		// 		console.log('[your_app] appended custom pill after native one');
		// 	} else {
		// 		// fallback: stick it next to the title
		// 		$('.page-head .title-area .flex').first().append($pill);
		// 		console.log('[your_app] native pill not found, appended to title-area');
		// 	}
		// }

		// Call it on refresh
		// set_custom_pill();
		
		// Optional: re-run it after status changes dynamically
		// frm.fields_dict.status.df.onchange = function() {
		// 	set_custom_pill();
		// };

		// if (cardmasters.utils && cardmasters.utils.sales_order_print_preview) {
        //     cardmasters.utils.sales_order_print_preview(frm);
        // } else {
        //     console.error('Cardmasters Utils not loaded. Check hooks.py');
        // }

    	// if (!frm.doc.__islocal) {
        // 	frappe.call({
        //     	method: 'frappe.client.get_list',
        //     	args: {
        //         	doctype: 'Job Card',
        //         	filters: { work_order: frm.doc.name },
        //         	fields: ['name', 'status', 'operation', 'employee']
        //     	},
        //     	callback: function(response) {
        //         	console.log(response.message);

        //         	if (response.message.length > 0) {
        //             	let html = '<table class="table table-bordered"><tr><th>Job Card</th><th>Operation</th><th>Employee</th><th>Status</th></tr>';
        //             	response.message.forEach(jc => {
        //                 	html += `<tr>
        //                             	<td><a href="/app/job-card/${jc.name}" target="_blank">${jc.name}</a></td>
        //                             	<td>${jc.operation}</td>
        //                             	<td>${jc.employee || 'N/A'}</td>
        //                             	<td>${jc.status}</td>
        //                         	</tr>`;
        //             	});
        //             	html += '</table>';
        //             	frm.fields_dict['custom_progress_summary'].$wrapper.html(html);
        //         	} else {
        //             	frm.fields_dict['custom_progress_summary'].$wrapper.html("<p>No Job Cards found.</p>");
        //         	}
        //     	}
        // 	});
    	// } else {
        // 	frappe.show_alert("Work Order is not yet saved. Job Cards will load after saving.");
        // 	frm.fields_dict['custom_progress_summary'].$wrapper.html("<p>Save the Work Order to view Job Cards.</p>");
    	// }

		

		// frm.add_custom_button('Material Request', () => {
		// 	frappe.new_doc('Material Request', {
		// 		material_request_type: 'Material Transfer',
		// 		work_order : frm.doc.name,
		// 		set_from_warehouse: 'MASTER WAREHOUSE - CM CDO'
		// 	})
		// })

		add_damages_and_returns_button(frm);

		if (frm.doc.docstatus === 1 && has_work_order_status_action_permissions(frm)) {
            frm.add_custom_button(__('Update Details'), function() {
                let d = new frappe.ui.Dialog({
                    title: __('Update Work Order Details'),
                    size: 'extra-large',
                    fields: [
                        {
                            label: 'Quantity',
                            fieldname: 'qty',
                            fieldtype: 'Float',
                            default: frm.doc.qty,
                            reqd: 1
                        },
                        {
                            label: 'Particulars',
                            fieldname: 'custom_particulars',
                            fieldtype: 'Text Editor',
                            default: frm.doc.custom_particulars
                        },
                        {
                            label: __('Operations'),
                            fieldname: 'operations',
                            fieldtype: 'Table',
                            options: 'Work Order Operation',
                            cannot_add_rows: false,
                            cannot_delete_rows: false,
                            in_place_edit: true,
                            data: (frm.doc.operations || []).map(row => ({
                                operation_row_name: row.name,
                                operation: row.operation,
                                is_subcontracting_operation: row.is_subcontracting_operation,
                                is_delegation_operation: row.is_delegation_operation,
                                workstation_type: row.workstation_type,
                                workstation: row.workstation,
                                sequence_id: row.sequence_id,
                                description: row.description,
                                time_in_mins: row.time_in_mins,
                                batch_size: row.batch_size
                            })),
                            fields: [
                                {
                                    fieldname: 'operation_row_name',
                                    fieldtype: 'Data',
                                    hidden: 1
                                },
                                {
                                    label: __('Operation'),
                                    fieldname: 'operation',
                                    fieldtype: 'Link',
                                    options: 'Operation',
                                    in_list_view: 1,
                                    columns: 2,
                                    reqd: 1,
                                    async onchange() {
                                        const row = this.doc;
                                        const operation = row.operation;
                                        const set_workstation = workstation => {
                                            // Dialog table rows are not always registered in
                                            // frappe.model.locals, so update their data directly.
                                            row.workstation = workstation || null;
                                            this.grid_row?.refresh_field('workstation');
                                        };

                                        if (!operation) {
                                            set_workstation(null);
                                            row.is_subcontracting_operation = 0;
                                            row.is_delegation_operation = 0;
                                            this.grid_row?.refresh_field('is_subcontracting_operation');
                                            this.grid_row?.refresh_field('is_delegation_operation');
                                            return;
                                        }

                                        const r = await frappe.db.get_value(
                                            'Operation',
                                            operation,
                                            ['workstation', 'is_subcontracting_operation', 'is_delegation_operation']
                                        );

                                        // Ignore a stale response if the user changed the operation again.
                                        if (row.operation !== operation) return;

                                        set_workstation(r.message?.workstation);
                                        row.is_subcontracting_operation = cint(r.message?.is_subcontracting_operation);
                                        row.is_delegation_operation = cint(r.message?.is_delegation_operation);
                                        this.grid_row?.refresh_field('is_subcontracting_operation');
                                        this.grid_row?.refresh_field('is_delegation_operation');
                                    }
                                },
                                {
                                    label: __('Is Subcontracting Operation'),
                                    fieldname: 'is_subcontracting_operation',
                                    read_only: 1,
                                    fieldtype: 'Check'
                                },
                                {
                                    label: __('Is Delegation Operation'),
                                    fieldname: 'is_delegation_operation',
                                    read_only: 1,
                                    fieldtype: 'Check'
                                },
                                {
                                    label: __('Workstation Type'),
                                    fieldname: 'workstation_type',
                                    fieldtype: 'Link',
                                    options: 'Workstation Type'
                                },
                                {
                                    label: __('Workstation'),
                                    fieldname: 'workstation',
                                    fieldtype: 'Link',
                                    options: 'Workstation',
                                    in_list_view: 1,
                                    columns: 2
                                },
                                {
                                    label: __('Sequence ID'),
                                    fieldname: 'sequence_id',
                                    fieldtype: 'Int',
                                    in_list_view: 1,
                                    columns: 1,
                                    default: 1,
                                    non_negative: 1
                                },
                                {
                                    label: __('Time (mins)'),
                                    fieldname: 'time_in_mins',
                                    fieldtype: 'Float',
                                    in_list_view: 1,
                                    columns: 1,
                                    default: 1,
                                    reqd: 1
                                },
                                {
                                    label: __('Batch Size'),
                                    fieldname: 'batch_size',
                                    fieldtype: 'Float',
                                    default: 1,
                                    non_negative: 1
                                },
                                {
                                    label: __('Operation Description'),
                                    fieldname: 'description',
                                    fieldtype: 'Small Text'
                                }
                            ]
                        }
                    ],
                    primary_action_label: __('Update'),
                    primary_action(values) {
                        return update(values);
                    }
                });
                async function update(values, confirmedProducedQty = null) {
                    d.disable_primary_action();
                    try {
                        const r = await frappe.call({
                            method: "cardmasters_app.cardmasters_app.api.work_order.update_work_order_details",
                            args: {
                                docname: frm.doc.name,
                                qty: values.qty,
                                particulars: values.custom_particulars,
                                operations: values.operations,
                                confirmed_produced_qty: confirmedProducedQty
                            },
                            freeze: true
                        });
                        if (r.message?.confirmation_required) {
                            frappe.confirm(r.message.message, () => update(values, r.message.produced_qty));
                        } else if (r.message === "Success") {
                            d.hide();
                            await frm.reload_doc();
                            frappe.show_alert({message: __('Details Updated'), indicator: 'green'});
                        }
                    } finally {
                        d.enable_primary_action();
                    }
                }
                d.show();
            }, __('Options'));

            frm.change_custom_button_type(__('Update Details'), null, 'primary');
        }

		add_repack_damage_button(frm);
		add_sourcing_buttons(frm);
		pull_material_request_details(frm);
	},

	sales_order: function(frm) {
		autofill_work_order_batch_source_fields(frm);
	},

	sales_order_item: function(frm) {
		autofill_work_order_batch_source_fields(frm);
	}
});

var autofill_work_order_batch_source_fields = function(frm) {
	if (!frm.is_new()) {
		return;
	}

	const updates = {};

	if (
		frm.fields_dict.custom_production_type &&
		(
			!frm.doc.custom_production_type ||
			(frm.doc.sales_order && frm.doc.custom_production_type === 'Make to Stock')
		)
	) {
		updates.custom_production_type = frm.doc.sales_order ? 'Make to Order' : 'Make to Stock';
	}

	if (
		frm.fields_dict.custom_document &&
		frm.doc.sales_order &&
		!frm.doc.custom_document
	) {
		updates.custom_document = 'Sales Order';
	}

	if (
		frm.fields_dict.custom_document_id &&
		frm.doc.sales_order &&
		!frm.doc.custom_document_id
	) {
		updates.custom_document_id = frm.doc.sales_order;
	}

	if (
		frm.fields_dict.custom_document_item_id &&
		frm.doc.sales_order_item &&
		!frm.doc.custom_document_item_id
	) {
		updates.custom_document_item_id = frm.doc.sales_order_item;
	}

	if (Object.keys(updates).length) {
		frm.set_value(updates);
	}
};

var is_work_order_button = function(label, expected) {
	return label === expected || label === __(expected);
};

var is_work_order_button_group = function(group, expected) {
	return group === expected || group === __(expected);
};

var has_work_order_status_action_permissions = function(frm) {
	return frm.has_perm('write') && frm.has_perm('cancel') && frm.has_perm('delete');
};

var cardmasters_job_cards_disabled = function() {
	const settings = frappe.boot.cardmasters_settings || {};
	return Boolean(Number(settings.disable_job_cards || 0));
};

var add_sourcing_buttons = function(frm) {
	if (frm.is_new() || frm.doc.docstatus === 2) {
		return;
	}

	const group = __('Sourcing');
	const company = frm.doc.company;
	const choices = ['Purchase Order', 'Purchase Receipt'].filter(dt => frappe.model.can_create(dt));
	if (choices.length) {
		frm.add_custom_button(__('Procure'), () => {
			const source = procurement_source(frm.doc);
			const dialog = new frappe.ui.Dialog({
				title: __('Procure'),
				fields: choices.map(doctype => ({
					fieldname: frappe.scrub(doctype), fieldtype: 'Button', label: __(doctype),
					click() {
						dialog.hide();
						return frappe.new_doc(doctype, { company }, doc => {
							doc.__procurement_source = source;
							if (!doc.items?.length) frappe.model.add_child(doc, doctype + ' Item', 'items');
							for (const row of doc.items) Object.assign(row, source);
						});
					}
				}))
			});
			dialog.show();
		}, group);
	}
	if (frappe.model.can_create('Purchase Order')) {
		frm.add_custom_button(__('Subcontract'), () => {
			frappe.new_doc('Purchase Order', { company, is_subcontracted: 1, custom_work_order: frm.doc.name });
		}, group);
	}

	if (frappe.model.can_create('Material Request')) {
		frm.add_custom_button(__('Delegate'), () => {
			frappe.new_doc('Material Request', {
				company, work_order: frm.doc.name, material_request_type: 'Manufacture',
				custom_for_branch: frm.doc.custom_production_branch
			});
		}, group);
	}
};

var add_damages_and_returns_button = function(frm) {
	if (
		frm.is_new() ||
		frm.doc.docstatus === 2 ||
		!frappe.model.can_create('Damages and Returns')
	) {
		return;
	}

	const today = frappe.datetime.get_today();

	frm.add_custom_button(__('Log Damages'), function() {
		frappe.new_doc('Damages and Returns', {
			work_order: frm.doc.name,
			date: today,
			date_of_damage_or_return: today
		});
	}, __('Options'));
};

var filter_work_order_make_buttons = function(frm) {
	if (!frm.custom_make_buttons) {
		return;
	}

	delete frm.custom_make_buttons['Pick List'];

	if (cardmasters_job_cards_disabled() || !frappe.model.can_create('Job Card')) {
		delete frm.custom_make_buttons['Job Card'];
	}

	if (!frm.has_perm('read') || !frappe.model.can_create('Stock Entry')) {
		delete frm.custom_make_buttons['Stock Entry'];
	}
};

var add_repack_damage_button = function(frm) {
	if (
		frm.is_new() ||
		frm.doc.docstatus === 2 ||
		!frappe.model.can_create('Stock Entry')
	) {
		return;
	}

	frm.add_custom_button(__('Repack Damage'), function() {
		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.work_order.get_repack_damage_stock_entry_defaults',
			args: {
				docname: frm.doc.name
			},
			freeze: true,
			freeze_message: __('Preparing Repack Stock Entry...'),
			callback: function(r) {
				const defaults = r.message || {};
				open_repack_damage_stock_entry(defaults);
			}
		});
	}, __('Options'));
};

var open_repack_damage_stock_entry = function(defaults) {
	frappe.model.with_doctype('Stock Entry', function() {
		const stock_entry = frappe.model.get_new_doc('Stock Entry');

		stock_entry.purpose = 'Repack';
		stock_entry.stock_entry_type = 'Repack';
		stock_entry.company = defaults.company;
		stock_entry.custom_work_order_for_repack = defaults.work_order;
		stock_entry.custom_sales_order = defaults.sales_order;
		stock_entry.custom_batched = 1;

		const row = frappe.model.add_child(stock_entry, 'Stock Entry Detail', 'items');
		row.item_code = defaults.production_item;
		row.item_name = defaults.item_name;
		row.qty = defaults.qty || 1;
		row.uom = defaults.stock_uom;
		row.stock_uom = defaults.stock_uom;
		row.conversion_factor = 1;
		row.t_warehouse = defaults.damage_warehouse;
		row.is_finished_item = 1;

		frappe.set_route('Form', 'Stock Entry', stock_entry.name);
	});
};

var pull_material_request_details = async function (frm) {
    // Inherit defaults only while drafting. Submitted edits go through Update Details.
    if (frm.doc.docstatus !== 0 || !frm.doc.material_request) {
        return;
    }

    const source_doc = frm.doc;
    const material_request = source_doc.material_request;

    try {
        // 2. Fetch the Parent Material Request Document
        let mr_doc = await frappe.db.get_doc("Material Request", material_request);

        // Exit only if the parent doc doesn't exist at all
        if (!mr_doc || frm.doc !== source_doc || frm.doc.docstatus !== 0
            || frm.doc.material_request !== material_request) {
            return;
        }

        // --- Map Parent-Level Branch Fields ---
        if (mr_doc.custom_for_branch && frm.doc.custom_for_branch !== mr_doc.custom_for_branch) {
            frm.set_value("custom_for_branch", mr_doc.custom_for_branch);
        }

        if (mr_doc.custom_production_branch && frm.doc.custom_production_branch !== mr_doc.custom_production_branch) {
            frm.set_value("custom_production_branch", mr_doc.custom_production_branch);
        }

        // --- Stop here if there are no child items to search through ---
        if (!mr_doc.items || !mr_doc.items.length) {
            return;
        }

        // 3. Match the child row inside the parent's items table
        let mr_item_row = null;

        // Primary Match: By material_request_item row ID
        if (frm.doc.material_request_item) {
            mr_item_row = mr_doc.items.find(row => row.name === frm.doc.material_request_item);
        }

        // A repeated generic code cannot identify which component is requested.
        if (!frm.doc.material_request_item && frm.doc.production_item) {
            const matches = mr_doc.items.filter(row => row.item_code === frm.doc.production_item);
            if (matches.length === 1) mr_item_row = matches[0];
        }

        // 4. Map value if found
        if (mr_item_row) {
            let target_val = mr_item_row.custom_particulars || "";

            // Only update if value is different (prevents form turning "Unsaved" unnecessarily)
            if (frm.doc.custom_particulars !== target_val) {
                frm.set_value("custom_particulars", target_val);
            }
        } else {
            let hint = `Checked material_request_item=${frm.doc.material_request_item || null} and production_item=${frm.doc.production_item || null}.`;
            frappe.msgprint({
                message: `Material Request linked, but could not match item row. ${hint}`,
                alert: true,
                indicator: "orange"
            });
        }
    } catch (e) {
        console.error("Error fetching Material Request details:", e);
    }
};

frappe.ui.form.on('Work Order Operation', {
	async operation(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		const operation = row.operation;
		const result = operation && await frappe.db.get_value('Operation', operation, ['is_subcontracting_operation', 'is_delegation_operation']);
		if (row.operation === operation) {
			return frappe.model.set_value(cdt, cdn, {
				is_subcontracting_operation: cint(result?.message?.is_subcontracting_operation),
				is_delegation_operation: cint(result?.message?.is_delegation_operation)
			});
		}
	},
});

function procurement_source(doc) {
	// Match the explicit WO source used by get_work_order_source. An older WO
	// with conflicting native references cannot safely supply a default.
	const field = { 'Sales Order': 'sales_order', 'Material Request': 'material_request' }[doc.custom_document];
	if (field) {
		const name = doc.custom_document_id || doc[field];
		return name ? { [field]: name } : {};
	}
	if (doc.custom_document || Boolean(doc.sales_order) === Boolean(doc.material_request)) return {};
	return doc.sales_order ? { sales_order: doc.sales_order } : { material_request: doc.material_request };
}

async function render_work_order_procurement(frm) {
	const wrapper = frm.fields_dict.custom_procurement_progress?.$wrapper;
	if (!wrapper) return;
	const request = frm.__procurement_request = (frm.__procurement_request || 0) + 1;
	const { sales_order, material_request } = procurement_source(frm.doc);
	const { progress_message, progress_card_styles, render_procurement_dashboard } = cardmasters.procurement;
	const has_source = sales_order || material_request;
	wrapper.html(progress_message(__('Loading procurement…')));
	const [groups, subcontracting] = await Promise.all([
		has_source ? frappe.xcall(
			sales_order ? 'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_procurement_progress'
				: 'cardmasters_app.cardmasters_app.api.material_request.get_procurement_progress',
			sales_order ? { sales_order_name: sales_order, include_materials: true } : { material_request }
		).catch(() => null) : null,
		frm.is_new() ? [] : cardmasters.procurement.load_subcontracting('Work Order', frm.doc.name)
	]);
	if (request !== frm.__procurement_request) return;
	const overview = groups ? render_procurement_dashboard(Object.entries(groups), sales_order ? 'Sales Order' : 'Material Request')
		: progress_message(has_source ? __('Procurement information unavailable.') : __('Link a Sales Order or Material Request to view procurement.'));
	const scope = groups ? progress_message(__('Purchasing activity is shared across all work for {0}.', [frappe.utils.escape_html(sales_order || material_request)])) : '';
	wrapper.html(progress_card_styles() + scope + overview + cardmasters.procurement.render_subcontracting(subcontracting));
}

frappe.ui.form.on('Work Order', {
	refresh: render_work_order_procurement,
	sales_order: render_work_order_procurement,
	material_request: render_work_order_procurement,
	custom_document: render_work_order_procurement,
	custom_document_id: render_work_order_procurement,
});
