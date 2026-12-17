(function() {
	const { render_progress_section, progress_message, escape_progress_value, progress_table,
		progress_card_styles, render_procurement_dashboard } = cardmasters.procurement;

	// For Project Automation
	let PROJECT_AUTOMATION_DISABLED = 0;
	let PROJECT_THRESHOLD = 100000; 
	let PROJECT_ITEMS = [];
	
	// For Custom Work Order Pill
	let WO_CONCLUDED_STATES = [];
	let WO_DRAFT_STATUS = 'Draft';
	let WO_NOT_STARTED_STATUS = 'Not Started';
	let WO_IN_PRODUCTION_STATUS = 'In Production';
	let WO_IN_CLAIMING_STATUS = 'In Claiming';
	
	async function make_purchase_order(frm) {
		const doc = frm.doc;
		const base = 'cardmasters_app.cardmasters_app.services.procurement_items.';
		const retail = await frappe.xcall(base + 'get_candidates', {
			company: doc.company, source_type: 'Sales Order', source_name: doc.name
		});
		if (frm.doc !== doc) return;
		const quantities = new Map(retail.map(row => [row.name, row.qty]));
		const items = doc.items.map(row => ({
			name: row.name, item_code: row.item_code, item_name: row.item_name, supplier: row.supplier,
			particulars: strip_html(row.custom_particulars || ''), uom: row.uom, __checked: 1,
			pending_qty: quantities.get(row.name) ??
				(flt(row.stock_qty) - frm.cscript.get_ordered_qty(row, doc)) / (row.conversion_factor || 1)
		})).filter(row => row.pending_qty > 0);
		if (!items.length) return frappe.new_doc('Purchase Order', { company: doc.company });

		const column = (fieldname, label, columns = 2, fieldtype = 'Data') =>
			({ fieldname, label, fieldtype, columns, read_only: 1, in_list_view: 1 });
		const dialog = new frappe.ui.Dialog({
			title: __('Select Items'), size: 'extra-large',
			fields: [
				{ fieldname: 'against_default_supplier', fieldtype: 'Check', label: __('Against Default Supplier'),
					onchange() {
						const table = dialog.get_field('items_for_po');
						table.df.data = items.filter(row => !dialog.get_value('against_default_supplier') || row.supplier);
						table.refresh();
					} },
				{ fieldname: 'items_for_po', fieldtype: 'Table', label: __('Select Items'), data: items,
					cannot_add_rows: true, cannot_delete_rows: true,
					fields: [column('item_code', __('Item')), column('item_name', __('Item name')),
						column('particulars', __('Particulars'), 3), column('pending_qty', __('Pending Qty'), 1, 'Float'),
						column('uom', __('UOM'), 1), column('supplier', __('Supplier'), 1)] }
			],
			primary_action_label: __('Create Purchase Order'),
			async primary_action(values) {
				const selected = dialog.get_field('items_for_po').grid.get_selected_children();
				if (!selected.length) return frappe.msgprint(__('Select at least one item.'));
				const { message } = await frappe.call({ method: base + 'make_selected_order', freeze: true,
					args: { source_name: doc.name, selected_rows: selected.map(row => row.name),
						default_supplier: values.against_default_supplier } });
				if (frm.doc !== doc || !message) return;
				dialog.hide();
				if (values.against_default_supplier) {
					frappe.route_options = { sales_order: doc.name };
					return frappe.set_route('List', 'Purchase Order');
				}
				frappe.model.sync(message);
				return frappe.set_route('Form', message.doctype, message.name);
			}
		});
		dialog.get_field('items_for_po').grid.only_sortable();
		dialog.show();
	}

	frappe.ui.form.on('Sales Order', {
		setup: function(frm) {
			frm.cscript.make_purchase_order = () => make_purchase_order(frm);

			// Desk caches forms; reset the reminder when navigating away or reopening.
			frappe.router.on('change', () => {
				frm.__payment_warning_order = null;
			});
			
			// 1. Access the bootinfo dictionary synchronously
			let settings = frappe.boot.cardmasters_settings;
			
			if (settings) {
				// 2. Hydrate Kill Switch
				PROJECT_AUTOMATION_DISABLED = settings.project_automation_disabled || 0;
				
				// 3. Hydrate Magic Number
				if (settings.item_price_threshold) {
					PROJECT_THRESHOLD = settings.item_price_threshold;
				}
				
				// 4. Populate Child Table Items
				if (settings.project_items_table) {
					PROJECT_ITEMS = settings.project_items_table.map(row => row.item_code);
				}
				
				// 5. Hydrate Work Order Statuses
				if (settings.wo_finished_items_workflow_state) {
					WO_CONCLUDED_STATES = settings.wo_finished_items_workflow_state.map(row => row.workflow_state);
				}
				if (settings.wo_draft_status) { WO_DRAFT_STATUS = settings.wo_draft_status; }
				if (settings.wo_not_started_status) { WO_NOT_STARTED_STATUS = settings.wo_not_started_status; }
				if (settings.wo_in_production_status) { WO_IN_PRODUCTION_STATUS = settings.wo_in_production_status; }
				if (settings.wo_in_claiming_status) { WO_IN_CLAIMING_STATUS = settings.wo_in_claiming_status; }
			}
		},

		onload: function(frm) {
			cardmasters.utils.setup_update_details_history(frm);
			set_branch_from_current_user_employee(frm);

			if (frm.is_new() && frm.doc.branch) {
				set_company_address_from_branch(frm);
			}
		},
		
		refresh: function(frm) {
			show_payment_requirement_warning(frm);
			const invalid_statuses = ['On Hold', 'Cancelled', 'Closed', 'Draft'];
			set_branch_from_current_user_employee(frm);
			
			// Set Secondary Status Pill
			cardmasters.utils.set_workflow_state_pill(frm, frm.doc.workflow_state);
			
			// Render Work Order Progress HTML block
			render_sales_order_progress(frm);
			
			// Set Update Items Button
			set_update_items_button(frm);
			if (frappe.model.can_write("Sales Order")) {
				if (!frm.is_new() && frm.doc.docstatus !== 2) {
					frm.add_custom_button(__("Sync Deadlines"), () => sync_deadlines(frm), __("Actions"));
				}
			}
			
			if (frm.doc.docstatus === 1 && frappe.model.can_create('Purchase Receipt')) {
				frm.add_custom_button(__('Purchase Receipt'), () => {
					frappe.model.open_mapped_doc({
						method: 'cardmasters_app.cardmasters_app.api.purchase_receipt.make_procurement_receipt',
						frm
					});
				}, __('Create'));
			}

			// Set Complaint, Quotation, and Credit Memo
			if (!frm.is_new() && !invalid_statuses.includes(frm.doc.status)) {
				if (frappe.model.can_create('Stock Entry')) {
					set_batched_material_transfer_button(frm);
				}
				// Artist card button can only be seen by the user with access
				if (frappe.model.can_create("Artist Card")) {
					set_artist_card_button(frm, invalid_statuses);
				}
				set_complaint_button(frm);
				set_credit_memo_button(frm);
				set_quotation_button(frm);
			}
			if (!frm.is_new() && frm.doc.docstatus === 0
				&& frm.doc.custom_payment_method === 'Credit Memo') {
				set_credit_memo_button(frm);
			}
			
			// Render Outstanding balance
			render_outstanding_balance(frm)

			// Render the customer's company-specific dashboard balance
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);
			
		},
		
		custom_delivery_time(frm) {
			if (frm.doc.custom_delivery_time) {
				return Promise.all(frm.doc.items.map(row =>
					frappe.model.set_value(row.doctype, row.name, "custom_delivery_time", frm.doc.custom_delivery_time)
				));
			}
		},

		custom_payment_method: function(frm) {
			if (frm.doc.custom_payment_method === 'Credit Memo') {
				return frm.set_value('custom_sponsored', 1);
			}
		},

		workflow_state: function(frm) {
			cardmasters.utils.set_workflow_state_pill(frm, frm.doc.workflow_state);
		},
		
		// Sales Channels
		custom_sales_channel: function(frm){
			validate_sales_partner(frm);
		},

		customer: function(frm) {
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);
		},

		company: function(frm) {
			render_customer_total_unpaid(frm);
			render_customer_sales_order_outstanding(frm);

			if (frm.doc.branch) {
				setTimeout(() => set_company_address_from_branch(frm), 300);
			}
		},
		
		// Grant stuff
		custom_grant: function(frm) {
			set_grant(frm);
		},
		
		// Declare lost
		before_workflow_action: (frm) => {
			return set_declare_lost_button(frm); 
		},
		
		// Project Validation
		validate: function(frm) {
			// If a project is already linked, proceed with save normally
			validate_project(frm);
		},

		branch(frm) {
			set_company_address_from_branch(frm);
		}
	});

	frappe.ui.form.on('Sales Order Item', {
        items_add(frm, cdt, cdn) {
            if (frm.doc.custom_delivery_time) {
                return frappe.model.set_value(cdt, cdn, "custom_delivery_time", frm.doc.custom_delivery_time);
            }
        },
		item_code(frm, cdt, cdn) {
			return apply_particulars_template(locals[cdt][cdn], template =>
				frappe.model.set_value(cdt, cdn, 'custom_particulars', template)
			);
		}
	});

	function has_particulars(value) {
		return value && (/<img\b/i.test(value) || value.replace(/<[^>]*>/g, '').trim());
	}

	function apply_particulars_template(row, apply) {
		const item_code = row.item_code;
		if (!item_code || has_particulars(row.custom_particulars)) return;

		return frappe.db.get_value('Item', item_code, 'custom_particulars_template').then(r => {
			const template = r.message?.custom_particulars_template;
			if (template && row.item_code === item_code && !has_particulars(row.custom_particulars)) {
				return apply(template);
			}
		});
	}

	function set_branch_from_current_user_employee(frm) {
		if (!frm.is_new() || frm.doc.branch || frm.__setting_employee_branch) {
			return;
		}

		frm.__setting_employee_branch = true;
		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_current_user_employee_branch',
			callback: function(r) {
				if (r.message && !frm.doc.branch) {
					frm.set_value('branch', r.message);
				}
			},
			always: function() {
				frm.__setting_employee_branch = false;
			}
		});
	}

	function set_batched_material_transfer_button(frm) {
		frm.add_custom_button(__('Batch Stock Entry'), function() {
			frappe.model.open_mapped_doc({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.make_batched_material_transfer',
				frm: frm
			});
		}, __('Create'));
	}
	
	async function sync_deadlines(frm) {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the Sales Order before syncing deadlines."));
			return;
		}

		const sales_order = frm.doc.name;
		const api = "cardmasters_app.cardmasters_app.api.sales_order";
		const preview = await frappe.xcall(`${api}.get_deadline_sync_preview`, {sales_order});
		if (!preview.documents.length) {
			frappe.msgprint(__("No linked Artist Card or Work Order deadlines need updating."));
			return;
		}

		const escape = frappe.utils.escape_html;
		const display = values => {
			const date = values.delivery_date ?? values.custom_delivery_date;
			const time = values.delivery_time ?? values.custom_delivery_time;
			const parts = [date ? frappe.datetime.str_to_user(date) : __("No date")];
			parts.push(time || __("No time"));
			return escape(parts.join(" · "));
		};
		const documents = preview.documents.map(({doctype, name, old, new: proposed}) =>
			`<li>${escape(__(doctype))} ${escape(name)}: ${display(old)} → ${display(proposed)}</li>`
		).join("");
		const message = `<p>${__("Apply these delivery schedule changes?")}</p>
			<ul style="max-height: 16rem; overflow-y: auto;">${documents}</ul>`;

		frappe.confirm(message, async () => {
			const {message: count} = await frappe.call({
				method: `${api}.sync_deadlines`,
				args: {sales_order, preview: JSON.stringify(preview)},
				freeze: true,
				freeze_message: __("Syncing deadlines...")
			});
			frappe.show_alert({message: __("Updated deadlines on {0} document(s).", [count]), indicator: "green"});
		});
	}

	function set_update_items_button(frm) {
		return cardmasters.updates.setup(frm, async ctx => {
				const {pending, access} = ctx;
				const proposed = pending?.proposal;
				const requesting = access.request;
				const approving = access.approve && !!pending;
				const sales_order = frm.doc.name;
				const status = await frappe.xcall(
					"cardmasters_app.cardmasters_app.services.sales_order_customer.customer_edit_status",
					{sales_order}
				);
				if (frm.doc.name !== sales_order) return;
				if (status.customer !== frm.doc.customer || status.modified !== ctx.modified) {
					await frm.reload_doc();
					frappe.msgprint(__("The Sales Order changed. Open Update Items again."));
					return;
				}
				
				// --- NO MORE 'opts' --- 
				// We hardcode the Sales Order specific parameters instead
				const cannot_add_row = false;
				const child_docname = "items";
				const child_meta = frappe.get_meta(`${frm.doc.doctype} Item`);
				
				// Manually check if any item has reserved stock 
				const has_reserved_stock = frm.doc.items.some(d => d.stock_reserved_qty > 0);
				
				// Optional chaining (?.) prevents errors if precision isn't found
				const get_precision = (fieldname) => child_meta.fields.find((f) => f.fieldname == fieldname)?.precision;
				
				// Store mapped data in a local variable instead of "this.data"
				let dialog_data = frm.doc.items.map((d) => {
					return {
						docname: d.name,
						name: d.name,
						item_code: d.item_code,
						delivery_date: d.delivery_date,
						custom_delivery_time: d.custom_delivery_time,
						schedule_date: d.schedule_date,
						conversion_factor: d.conversion_factor,
						qty: d.qty,
						rate: d.rate,
						uom: d.uom,
						fg_item: d.fg_item,
						fg_item_qty: d.fg_item_qty,
						custom_particulars: d.custom_particulars
					};
				});
				
				if (proposed) {
					dialog_data = proposed.rows.map(row => ({...row, name: row.docname || frappe.utils.get_random(10)}));
				}
				let pending_templates = 0;
				const fields = [
					{ fieldtype: "Data", fieldname: "docname", read_only: 1, hidden: 1 },
					{
						fieldtype: "Link",
						fieldname: "item_code",
						options: "Item",
						in_list_view: 1,
						read_only: 0,
						disabled: 0,
						label: __("Item Code"),
						get_query: function () {
							return { query: "erpnext.controllers.queries.item_query", filters: { is_sales_item: 1 } };
						},
						onchange: function () {
							const me = this;
							const row = this.doc;
							const table = dialog.fields_dict.trans_items;
							const pending = apply_particulars_template(row, template => {
								if (!table.df.data.includes(row)) return;
								row.custom_particulars = template;
								table.grid.grid_rows.find(grid_row => grid_row.doc === row)
									?.refresh_field("custom_particulars");
							});
							if (pending) {
								pending_templates++;
								dialog.disable_primary_action();
								const finish_lookup = () => {
									pending_templates--;
									if (!pending_templates) dialog.enable_primary_action();
								};
								pending.then(finish_lookup, finish_lookup);
							}
							if (!row.item_code) return;
							frm.call({
								method: "erpnext.stock.get_item_details.get_item_details",
								args: {
									doc: frm.doc,
									args: {
										item_code: this.value,
										set_warehouse: frm.doc.set_warehouse,
										customer: dialog.get_value("new_customer") || frm.doc.customer,
										currency: frm.doc.currency,
										conversion_rate: frm.doc.conversion_rate,
										price_list: frm.doc.selling_price_list,
										price_list_currency: frm.doc.price_list_currency,
										plc_conversion_rate: frm.doc.plc_conversion_rate,
										company: frm.doc.company,
										order_type: frm.doc.order_type,
										is_pos: cint(frm.doc.is_pos),
										ignore_pricing_rule: frm.doc.ignore_pricing_rule,
										doctype: frm.doc.doctype,
										name: frm.doc.name,
										qty: me.doc.qty || 1,
										uom: me.doc.uom,
										pos_profile: cint(frm.doc.is_pos) ? frm.doc.pos_profile : "",
										tax_category: frm.doc.tax_category,
										child_doctype: frm.doc.doctype + " Item",
									},
								},
								callback: function (r) {
									if (r.message) {
										const { qty, price_list_rate: rate, uom, conversion_factor, bom_no } = r.message;
										const row = dialog.fields_dict.trans_items.df.data.find((doc) => doc.idx == me.doc.idx);
										if (row) {
											Object.assign(row, {
												conversion_factor: me.doc.conversion_factor || conversion_factor,
												uom: me.doc.uom || uom,
												qty: me.doc.qty || qty,
												rate: me.doc.rate || rate,
												bom_no: bom_no,
											});
											dialog.fields_dict.trans_items.grid.refresh();
										}
									}
								},
							});
						},
					},
					{
						fieldtype: "Link",
						fieldname: "uom",
						options: "UOM",
						read_only: 0,
						label: __("UOM"),
						reqd: 1,
						onchange: function () {
							frappe.call({
								method: "erpnext.stock.get_item_details.get_conversion_factor",
								args: { item_code: this.doc.item_code, uom: this.value },
								callback: (r) => {
									if (!r.exc) {
										if (this.doc.conversion_factor == r.message.conversion_factor) return;
										this.doc.conversion_factor = r.message.conversion_factor;
										dialog.fields_dict.trans_items.grid.refresh();
									}
								},
							});
						},
					},
					{ fieldtype: "Date", fieldname: "delivery_date", in_list_view: 1, label: __("Delivery Date"), reqd: 1 },
					{ fieldtype: "Time", fieldname: "custom_delivery_time", in_list_view: 1, label: __("Delivery Time"), default: frm.doc.custom_delivery_time },
					{ fieldtype: "Float", fieldname: "conversion_factor", label: __("Conversion Factor"), precision: get_precision("conversion_factor") },
					{ fieldtype: "Float", fieldname: "qty", default: 0, read_only: 0, in_list_view: 1, label: __("Qty"), precision: get_precision("qty") },
					{ fieldtype: "Currency", fieldname: "rate", options: "currency", default: 0, read_only: 0, in_list_view: 1, label: __("Rate"), precision: get_precision("rate") },
					{ fieldtype: "Text Editor", fieldname: "custom_particulars", in_list_view: 1, label: __("Particulars") },
				];
				
				let selected_customer = proposed?.customer || status.customer;
				const detail_fields = [
					["contact_person", __("Contact Person"), "Contact", "frappe.contacts.doctype.contact.contact.contact_query"],
					["customer_address", __("Billing Address"), "Address", "frappe.contacts.doctype.address.address.address_query"],
					["shipping_address_name", __("Shipping Address"), "Address", "frappe.contacts.doctype.address.address.address_query"]
				];

				let dialog = new frappe.ui.Dialog({
					title: approving ? __("Review Update") : requesting ? __("Request Update") : __("Update Items"),
					size: "extra-large",
					fields: [
						{fieldtype: "HTML", fieldname: "request_summary"},
						...(requesting ? [{fieldtype: "Small Text", fieldname: "request_reason", label: __("Reason (optional)"), default: pending?.reason || ""}] : []),
						...(status.locked ? [{
							fieldtype: "HTML",
							fieldname: "customer_lock_message",
							options: frappe.utils.escape_html(status.lock_reason || __("Customer edit is permanently locked."))
						}] : [{
							fieldtype: "Link", fieldname: "new_customer", label: __("Customer"),
							options: "Customer", default: selected_customer, reqd: 1,
							get_query: () => ({filters: {disabled: 0}}),
							onchange: function () {
								const customer = this.get_value();
								if (customer === selected_customer) return;
								selected_customer = customer;
								for (const [fieldname] of detail_fields) {
									dialog.set_value(fieldname, customer === status.customer
										? status.customer_details[fieldname] : null);
								}
							}
						}, ...detail_fields.map(([fieldname, label, options, query]) => ({
							fieldtype: "Link", fieldname, label, options,
							default: proposed ? proposed[fieldname] : status.customer_details[fieldname],
							get_query: () => ({
								query,
								filters: {link_doctype: "Customer", link_name: selected_customer || ""}
							})
						}))]),
						{ fieldname: "trans_items", fieldtype: "Table", label: "Items", cannot_add_rows: cannot_add_row, in_place_edit: false, reqd: 1, data: dialog_data, get_data: () => { return dialog_data; }, fields: fields }
					],
					primary_action: function () {
						if (pending_templates) return;
						if (!requesting && has_reserved_stock) {
							frappe.confirm(
								__("The reserved stock will be released when you update items. Are you certain you wish to proceed?"),
								() => this.update_items()
							);
						} else {
							this.update_items();
						}
					},
					
					update_items: function () {
						const values = this.get_values();
						if (!values) return;
						
						const trans_items = values.trans_items
						.filter((item) => !!item.item_code)
						.map((item) => {
							if (item.custom_particulars) {
								item.custom_particulars = String(item.custom_particulars).trim();
							}
							item.price_list_rate = item.rate;
							return item;
						});
						if (requesting) return cardmasters.updates.send(this, frm, ctx, trans_items, values);
						const customer = values.new_customer;
						const customer_changed = !status.locked && customer && customer !== status.customer;
						const customer_details = {};
						if (!status.locked) {
							for (const [fieldname] of detail_fields) {
								const value = values[fieldname] || null;
								const original = customer_changed ? null : status.customer_details[fieldname] || null;
								if (value !== original) customer_details[fieldname] = value;
							}
						}
						const details_changed = Object.keys(customer_details).length > 0;

						// PHASE 3: Define final execution API (Helper Function)
						const proceed_with_update = (project_name = null) => {
							if (approving) return cardmasters.updates.send(this, frm, ctx, trans_items, values, project_name);
							frappe.call({
								method: "cardmasters_app.cardmasters_app.api.sales_order.update_custom_child_fields",
								freeze: true,
								args: {
									parent_doctype: frm.doc.doctype,
									trans_items: trans_items,
									parent_doctype_name: frm.doc.name,
									child_docname: child_docname,
									new_project_name: project_name,
									new_customer: customer_changed ? customer : undefined,
									expected_customer: customer_changed || details_changed ? status.customer : undefined,
									customer_details: details_changed ? customer_details : undefined,
									expected_modified: status.modified
								},
								callback: function () {
									frm.reload_doc();
								},
							});
							this.hide();
							refresh_field("items");
						};
						
						// PHASE 2: Define Project Check Logic (Helper Function)
						const check_project_and_proceed = () => {
							if (!frm.doc.project) {
								let needs_project = trans_items.some(item => item_requires_project(item, frm));
								
								if (needs_project) {
									let project_prompt = frappe.prompt([
										{ fieldtype: 'HTML', fieldname: 'instruction_message', options: '<div style="margin-bottom: 15px; font-size: 13px; color: var(--text-muted);">Updating this Sales Order introduces high-value items (100K+) or project-specific items.<br><br><b>A Project is required to proceed.</b> Please enter a unique name below to automatically create and link the project.</div>' },
										{ label: 'Project Name', fieldname: 'project_name', fieldtype: 'Data', reqd: 1 }
									], function(values) {
										if (approving) return proceed_with_update(values.project_name);
										frappe.call({
											method: "cardmasters_app.cardmasters_app.api.sales_order.create_project_for_sales_order",
											args: {
												project_name: values.project_name,
												branch: frm.doc.branch
											},
											callback: function(r) {
												if (r.message) {
													frappe.hide_progress();
													frappe.show_alert({message: `Project ${r.message} created and will be linked.`, indicator: 'green'});
													proceed_with_update(r.message);
												} else {
													frappe.hide_progress();
												}
											},
											error: () => frappe.hide_progress()
										});
									}, 'Project Required', 'Create & Update');
									
									// 🎨 Phase 2 Polish: Gray out background behind Project prompt
									project_prompt.$wrapper.css('background-color', 'rgba(30, 30, 30, 0.75)');
									return; 
								}
							}
							proceed_with_update();
						};
						
						if (customer_changed) {
							frappe.confirm(
								__("Apply this order’s PO, prices, taxes and payment terms to the selected customer? Blank billing, shipping and contact fields will use the selected customer’s defaults."),
								check_project_and_proceed
							);
						} else {
							check_project_and_proceed();
						}
					},
					primary_action_label: approving ? __("Approve & Update") : requesting ? (pending ? __("Save Request") : __("Request Update")) : __("Update"),
				});
				
				dialog.show();
				cardmasters.updates.decorate(dialog, frm, ctx);
			});
	}

	function set_artist_card_button(frm, invalid_statuses) {
		if (!invalid_statuses.includes(frm.doc.status)) {
			frm.add_custom_button(__('Artist Card'), function() {
				frappe.new_doc('Artist Card', {
					sales_order: frm.doc.name,
					customer: frm.doc.customer,
					deadline: frm.doc.delivery_date,
					date_created: frappe.datetime.get_today(),
					rush_order: frm.doc.custom_rush_order,
				});
			}, __('Create'));
		}
	}
	
	function set_complaint_button(frm) {
		frm.add_custom_button(__('Complaint'), function() {
			frappe.new_doc('Complaint', {
				sales_order: frm.doc.name,
				customer: frm.doc.customer,
			});
		}, __('Create'));
	}
	
	function show_payment_requirement_warning(frm) {
		if (frm.doc.docstatus !== 1 || frm.__payment_warning_order === frm.doc.name) {
			return;
		}
		const name = frm.doc.name;
		frm.__payment_warning_order = name;
		frappe.call({
			method: 'cardmasters_app.cardmasters_app.services.sales_order_payment_requirements.get_payment_requirement_warnings',
			args: {sales_order: name},
			callback: function(r) {
				const warnings = r.message || [];
				const route = frappe.get_route();
				if (frm.doc.name !== name || frm.doc.docstatus !== 1 || !warnings.length
					|| route[0] !== 'Form' || route[1] !== 'Sales Order' || route[2] !== name) {
					return;
				}
				frappe.msgprint({
					title: __('Missing Payment Requirement'),
					indicator: 'orange',
					message: warnings.map(message => frappe.utils.escape_html(message)).join('<br>')
						+ '<br><br>' + __('This is a reminder only. You can continue working with this submitted Sales Order.'),
				});
			},
		});
	}

	function set_credit_memo_button(frm) {
		frm.add_custom_button(__('Credit Memo'), function() {
			// Get the address display string (or empty string if null)
			let raw_address = frm.doc.address_display || "";
			
			// Clean HTML tags (replace <br> with comma, then strip other tags)
			let clean_address = raw_address
			.replace(/<br\s*[\/]?>/gi, ", ")       // 1. Replace all <br>, <br/>, or <BR> tags with a comma and space
			.replace(/<\/?[^>]+(>|$)/g, "")        // 2. Strip all other HTML tags (like <div> or <span>)
			.replace(/\s\s+/g, ' ')                // 3. Collapse multiple consecutive spaces into a single space
			.trim()                                // 4. Remove whitespace and newlines from the start and end of the string
			.replace(/,\s*$/, "");                 // 5. Remove a comma (and any trailing space) if it's at the very end
			
			frappe.new_doc('Credit Memo', {
				sales_order: frm.doc.name,
				customer: frm.doc.customer,
				address: frm.doc.customer_address,
				address_display: clean_address,
			}, function(credit_memo) {
				set_credit_memo_sponsored_items(frm, credit_memo);
			});
		}, __('Create'));
	}

	function set_credit_memo_sponsored_items(frm, credit_memo) {
		(credit_memo.sponsored_items_table || []).splice(0);

		(frm.doc.items || []).forEach(function(item) {
			let row = frappe.model.add_child(
				credit_memo,
				'Credit Memo Sponsored Item',
				'sponsored_items_table'
			);

			row.item_code = item.item_code;
			row.particulars = item.custom_particulars || item.description || item.item_name;
			row.quantity = item.qty;
			row.rate = item.rate;
			row.amount = item.amount;
			row.sponsored_rate = item.rate;
			row.sales_order_item = item.name;
		});
	}
	
	function set_quotation_button(frm) {
		frm.add_custom_button(__('Quotation'), function() {
			frappe.model.open_mapped_doc({
				method: "cardmasters_app.cardmasters_app.api.sales_order.make_quotation_from_so",
				frm: frm
			});
		}, __("Create"));
	}
	
	async function render_sales_order_progress(frm) {
		const production_review = cardmasters.production.refresh(frm);
		const render_id = frm.__so_progress_render_id = (frm.__so_progress_render_id || 0) + 1;
		const summary = frm.fields_dict.custom_progress_summary?.$wrapper;
		const backjobs = frm.fields_dict.custom_backjob_summary?.$wrapper;
		const dashboard = frm.fields_dict.custom_procurement_progress?.$wrapper;
		if (frm.is_new()) {
			dashboard?.html(progress_message(__("Save this Sales Order to view procurement.")));
			summary?.empty();
			backjobs?.empty();
			return;
		}

		const sales_order_name = frm.doc.name;
		dashboard?.html(progress_message(__("Loading procurement…")));
		const [review, work_orders, procurement, subcontracting] = await Promise.all([
			production_review,
			frappe.xcall('frappe.client.get_list', {
				doctype: 'Work Order',
				filters: { docstatus: ['!=', 2] },
				or_filters: [
					['Work Order', 'sales_order', '=', sales_order_name],
					['Work Order', 'custom_document_id', '=', sales_order_name]
				],
				fields: ['name', 'workflow_state', 'status', 'qty', 'custom_bypass', 'sales_order_item',
					'custom_document_id', 'custom_document_item_id', 'custom_production_type'],
				limit_page_length: 0
			}).catch(() => null),
			frappe.xcall(
				'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_procurement_progress',
				{ sales_order_name, include_materials: true }
			).catch(() => null),
			dashboard ? cardmasters.procurement.load_subcontracting('Sales Order', sales_order_name) : []
		]);
		if (frm.__so_progress_render_id !== render_id || frm.doc.name !== sales_order_name) return;

		const all_groups = Object.entries(procurement || {});
		dashboard?.html(progress_card_styles() + (procurement
			? render_procurement_dashboard(all_groups)
			: progress_message(__('Procurement information unavailable.'))) + cardmasters.procurement.render_subcontracting(subcontracting));

		const [withdrawals_by_work_order, batch_delivery_by_work_order] = await Promise.all([
			new Promise(resolve => load_work_order_withdrawals(work_orders || [], resolve)),
			work_orders?.length ? load_sales_order_batch_delivery(sales_order_name) : {}
		]);
		if (frm.__so_progress_render_id !== render_id || frm.doc.name !== sales_order_name) return;

		const items = frm.doc.items || [];
		const standard_work_orders = work_orders?.filter(wo => wo.custom_production_type !== 'Backjob') || [];
		const backjob_work_orders = work_orders?.filter(wo =>
			wo.custom_production_type === 'Backjob' && wo.custom_document_id === sales_order_name
		) || [];
		const work_order_items = new Set(standard_work_orders.map(wo => wo.sales_order_item));
		const backjob_items = new Set(backjob_work_orders.map(wo => wo.custom_document_item_id));
		const procurement_rows = new Map(all_groups.filter(([, group]) => group.service_row));
		const work_order_cards = render_work_order_cards(
			items.filter(item => !procurement_rows.has(item.name) || work_order_items.has(item.name)),
			standard_work_orders, 'sales_order_item', withdrawals_by_work_order,
			batch_delivery_by_work_order, procurement_rows, review
		);
		const backjob_cards = render_work_order_cards(
			items.filter(item => backjob_items.has(item.name)),
			backjob_work_orders, 'custom_document_item_id', withdrawals_by_work_order,
			batch_delivery_by_work_order
		);
		const styles = progress_card_styles();
		summary?.html(styles + render_progress_section(
			__('Work Order Progress'), work_orders
				? work_order_cards || progress_message(__('No Work Order progress to show.'))
				: progress_message(__('Work Order progress unavailable.'))
		));
		backjobs?.html(styles + render_progress_section(
			__('Backjobs'), work_orders
				? backjob_cards || progress_message(__('No Backjob Work Orders found.'))
				: progress_message(__('Backjob progress unavailable.')),
			true
		));
	}

	function load_sales_order_batch_delivery(sales_order_name) {
		return new Promise(resolve => {
			frappe.call({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_batch_transit',
				args: { sales_order_name },
				callback: response => resolve(response.message || {}),
				error: () => resolve(null)
			});
		});
	}

	function load_work_order_withdrawals(work_orders, callback) {
		const work_order_names = work_orders.map(wo => wo.name);
		if (!work_order_names.length) {
			callback({});
			return;
		}

		frappe.call({
			method: 'frappe.client.get_list',
			args: {
				doctype: 'Stock Entry',
				filters: {
					work_order: ['in', work_order_names],
					stock_entry_type: 'Material Transfer for Manufacture',
					docstatus: 1
				},
				fields: ['name', 'work_order'],
				order_by: 'posting_date asc, posting_time asc, creation asc',
				limit: 0
			},
			callback: function(response) {
				const grouped = {};
				(response.message || []).forEach(stock_entry => {
					if (!grouped[stock_entry.work_order]) {
						grouped[stock_entry.work_order] = [];
					}
					grouped[stock_entry.work_order].push(stock_entry.name);
				});
				callback(grouped);
			},
			error: function() {
				// Keep the progress UI usable if this user cannot read Stock Entries.
				callback({});
			}
		});
	}

	function render_work_order_cards(
		items, work_orders, row_link_field, withdrawals_by_work_order, batch_delivery_by_work_order, procurement_rows, review
	) {
		const issues = new Map((review?.comparisons || []).filter(c => c.issue).map(c => [c.work_order, c.issue]));
		return items.map(so_item => {
			const linked_work_orders = work_orders.filter(wo => wo[row_link_field] === so_item.name);
			const balance = review?.balances?.[so_item.name];
			let rows = linked_work_orders.map(wo => `
					<tr>
						<td><a href="/app/work-order/${encodeURIComponent(wo.name)}" target="_blank"><strong>${escape_progress_value(wo.name)}</strong></a>
							${issues.has(wo.name) ? `<div class="text-warning">${escape_progress_value(issues.get(wo.name))}</div>` : ""}
							${["Closed", "Stopped"].includes(wo.status) ? `<div class="text-muted">${__("Archived")}</div>` : ""}
						</td>
						<td class="text-right">${escape_progress_value(wo.qty)}</td>
						<td>${get_work_order_production_status(wo, escape_progress_value)}</td>
						<td>${render_withdrawal_links(withdrawals_by_work_order[wo.name] || [], escape_progress_value)}</td>
						<td>${wo.status === 'Completed' ? __('Consumption entry submitted') : __('No consumption entry submitted')}</td>
						<td class="so-progress-delivery">${escape_progress_value(get_work_order_delivery_status(wo, batch_delivery_by_work_order))}</td>
					</tr>`).join('');

			if (!linked_work_orders.length) {
				rows += `<tr class="so-progress-empty"><td colspan="6">${__('No Work Order created')}</td></tr>`;
			}
			if (balance && (!procurement_rows.has(so_item.name) || linked_work_orders.length)) {
				const label = balance.ambiguous ? __("Check Work Order links. Totals incomplete.") :
					__("Allocated {0} · Manufactured {1} · Needs Work Orders {2} · Minimum order {3} ({4})",
						[balance.allocation, balance.manufactured, balance.remaining, balance.minimum].map(v => flt(v, 9)).concat(so_item.stock_uom));
				rows += `<tr><td colspan="6" class="${balance.ambiguous || balance.minimum > balance.ordered ? 'text-danger' : 'text-muted'}">${escape_progress_value(label)}</td></tr>`;
			}

			return render_progress_card(so_item, progress_table([
				__('Work Order'), __('Qty'), __('Production Status'), __('Withdrawals'),
				__('Consumption Status'), __('Delivery Status')
			], rows, 'so-progress-wo-table'));
		}).join('');
	}

	function render_progress_card(item, content) {
		const safe = escape_progress_value;
		return `<section class="so-progress-card">
			<div class="so-progress-card__meta">
				<div class="so-progress-card__row">${__('SO Row #')}: ${safe(item.idx)}</div>
				<div class="so-progress-card__item">${__('Item Code')}: ${safe(item.item_code)}: ${safe(item.item_name)}</div>
				<div class="so-progress-card__particulars"><span>${__('Particulars')}:</span> ${safe(strip_html((item.custom_particulars || '').replace(/<img\b[^>]*>/gi, () => __('[Image]'))))}</div>
				<div class="so-progress-card__quantity">${__('Quantity')}: ${safe(item.qty)}</div>
			</div>
			${content}
		</section>`;
	}

	function get_work_order_production_status(wo, safe) {
		if (WO_CONCLUDED_STATES.includes(wo.workflow_state)) {
			return `<span class="status-concluded">${__('Production Concluded')}</span>`;
		}
		return safe(wo.workflow_state || '');
	}

	function get_work_order_delivery_status(wo, batch_delivery_by_work_order) {
		const balances = batch_delivery_by_work_order && batch_delivery_by_work_order[wo.name];
		const locations = [
			['qty', __('In Transit to Branch')],
			['consignment_qty', __('In Consignment')]
		];
		const location_statuses = locations
			.filter(([field]) => balances && Number(balances[field]) > 0)
			.map(([field, label]) => {
				const quantity = format_number(balances[field]);
				return `${label}\n${quantity} ${balances.stock_uom || ''} (${__('batch total')})`;
			});
		if (location_statuses.length) {
			return location_statuses.join('\n\n');
		}
		const status = wo.custom_bypass == 1
			? `${WO_IN_CLAIMING_STATUS} (${__('Bypassed')})`
			: (wo.workflow_state === WO_IN_CLAIMING_STATUS ? WO_IN_CLAIMING_STATUS : __('Not In Claiming'));
		return batch_delivery_by_work_order === null ? `${status}\n${__('Batch location status unavailable')}` : status;
	}

	function render_withdrawal_links(stock_entry_names, safe) {
		if (!stock_entry_names.length) return __('None');
		return stock_entry_names.map(name => {
			return `<a class="so-progress-withdrawal" href="/app/stock-entry/${encodeURIComponent(name)}" target="_blank">${safe(name)}</a>`;
		}).join('');
	}

	function render_outstanding_balance(frm) {
		if (frm.doc.docstatus === 1) {
			frappe.call({
				method: 'cardmasters_app.cardmasters_app.api.sales_order.get_sales_order_outstanding',
				args: { so_name: frm.doc.name },
				callback: function(r) {
					if (r.message !== undefined && r.message !== frm.doc.custom_outstanding_balance) {
						// Update locally and refresh UI without making the form dirty
						frm.doc.custom_outstanding_balance = r.message;
						frm.refresh_field('custom_outstanding_balance');
					}
				}
			});
		}
	}

	function render_customer_total_unpaid(frm) {
		const field = frm.get_field('custom_total_unpaid');
		if (!field?.$wrapper) return;

		field.$wrapper.empty().css('margin-bottom', '16px');
		if (!frm.doc.customer || !frm.doc.company) return;

		const customer = frm.doc.customer;
		const company = frm.doc.company;

		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_customer_dashboard_balance',
			args: { customer, company },
			callback: function(r) {
				if (frm.doc.customer !== customer || frm.doc.company !== company) return;

				const info = r.message;
				if (!info) {
					field.$wrapper.text(__('No customer balance available for this company'));
					return;
				}

				const amount = Number(info.balance_amount) || 0;
				const amount_element = $('<strong>', {
					text: format_currency(amount, info.currency),
				});

				if (amount > 0) {
					amount_element.css('color', 'var(--red-600, #dc3545)');
				}

				field.$wrapper
					.empty()
					.append($('<span>', { text: `${__('Total Unpaid')}: ` }), amount_element);
			}
		});
	}

	function render_customer_sales_order_outstanding(frm) {
		const field = frm.get_field('custom_total_unpaid_sales_orders');
		if (!field?.$wrapper) return;

		field.$wrapper.empty().css('margin-bottom', '16px');
		if (!frm.doc.customer || !frm.doc.company) return;

		const customer = frm.doc.customer;
		const company = frm.doc.company;

		frappe.call({
			method: 'cardmasters_app.cardmasters_app.api.sales_order.get_customer_sales_order_outstanding',
			args: { customer, company },
			callback: function(r) {
				if (frm.doc.customer !== customer || frm.doc.company !== company) return;

				const amount = Number(r.message) || 0;
				const amount_element = $('<strong>', {
					text: format_currency(amount, frm.doc.currency),
				});

				if (amount > 0) {
					amount_element.css('color', 'var(--red-600, #dc3545)');
				}

				field.$wrapper
					.empty()
					.append($('<span>', { text: `${__('Total Unpaid Sales Orders')}: ` }), amount_element);
			}
		});
	}
	
	function validate_sales_partner(frm) {
		frappe.call({
			method: "frappe.client.get_value",
			args: {
				doctype: "Sales Channel",
				filters: { name: frm.doc.custom_sales_channel },
				fieldname: "has_sales_partner"
			},
			callback: function(response) {
				if (response.message) {
					let has_sales_partner = response.message.has_sales_partner;
					if (has_sales_partner){
						frm.set_df_property('sales_partner', 'reqd', 1);
					}else{
						frm.set_df_property('sales_partner', 'reqd', 0);
					}
				}
			}
		});
	}
	
	function set_grant(frm) {
		if (frm.doc.custom_grant) {
			frappe.db.get_value('Grant', frm.doc.custom_grant, 'available_balance', (r) => {
				if (r && r.available_balance !== undefined) {
					let available = r.available_balance;
					let color = (available < frm.doc.grand_total) ? 'red' : 'blue';
					frm.set_intro(`Current Grant Balance: ${format_currency(available)}`, color);
				}
			});
		} else {
			frm.set_intro(null);
		}
	}
	
	function set_declare_lost_button(frm) {
		if (frm.selected_workflow_action === 'Declare Lost') {
			
			// Return a Promise to pause the workflow execution until the dialog is handled
			return new Promise((resolve, reject) => {
				frappe.dom.unfreeze();
				frappe.prompt([
					{
						// Define the field inside the popup dialog
						label: 'Input Lost Reason',
						fieldname: 'custom_lost_reason',
						fieldtype: 'Link', // Can be Data, Text, Select, etc.
						options: 'Sales Order Lost Reason',
						reqd: 1 // 1 means mandatory, 0 means optional
					}
				],
				function(values){
					// 1. Set value on the form model (does NOT bypass server hooks)
					frm.set_value('custom_lost_reason', values.custom_lost_reason);
					
					// 2. Save the form so the value persists through the proper save lifecycle
					frm.save()
					.then(() => {
						// 3. Resolve the promise to let the workflow finish its transition
						resolve();
					})
					.catch(() => {
						frappe.msgprint(__('Failed to save to database.'));
						reject(); // Stop workflow if the save fails
					});
				},
				'Input Required', // Title of the Dialog Box
				'Submit' // Text on the Dialog Button
			);
			
			// If the user closes the dialog box without submitting, cancel the workflow action
			$('.frappe-control[data-fieldname="custom_lost_reason"]').closest('.modal').on('hidden.bs.modal', function() {
				reject(); 
			});
		});
	}
}

	function validate_project(frm) {
		if (frm.doc.project) {
			return;
		}
		
		let needs_project = frm.doc.items && frm.doc.items.some(item => item_requires_project(item, frm));
		
		// 3. If condition is met and we aren't already processing a prompt
		if (needs_project && !frm.doc.__project_creation_in_progress) {
			
			// Halt the standard save process so we can wait for user input
			frappe.validated = false; 
			
			// Show prompt to the user
			frappe.prompt([
				{
					// Adding an HTML field to display the message
					fieldtype: 'HTML',
					fieldname: 'instruction_message',
					options: '<div style="margin-bottom: 15px; font-size: 13px; color: var(--text-muted);">This Sales Order contains high-value items (100K+) or project-specific items.<br><br><b>A Project is required to proceed.</b> Please enter a unique name below to automatically create and link the project.</div>'
				},
				{
					label: 'Project Name',
					fieldname: 'project_name',
					fieldtype: 'Data',
					reqd: 1
				}
			], function(values){
				// ON CONFIRM: Set a flag to prevent infinite loops
				frm.doc.__project_creation_in_progress = true; 
				
				// Show a loading indicator
				frappe.show_progress('Creating Project', 50, 100, 'Please wait');
				
				// Create the Project document via API
				frappe.call({
					method: "cardmasters_app.cardmasters_app.api.sales_order.create_project_for_sales_order",
					args: {
						project_name: values.project_name,
						branch: frm.doc.branch
					},
					callback: function(r) {
						frappe.hide_progress();
						if (r.message) {
							// Link the newly created Project to the Sales Order
							frm.set_value('project', r.message);
							frappe.show_alert({message: `Project ${r.message} created and linked.`, indicator: 'green'});
							
							// Reset the flag right before saving so the system is clean
							frm.doc.__project_creation_in_progress = false;
							
							// Trigger the save process again
							frm.save();
						}
					},
					// ERROR HANDLER: Closes the loophole for duplicate names
					error: function(r) {
						frappe.hide_progress();
						// Reset flag if project creation fails so the prompt can trigger again
						frm.doc.__project_creation_in_progress = false; 
					}
				});
			}, 'Project Required', 'Create & Save');
		}
	}

	// This is a helper function to check items for projects
	function item_requires_project(item, frm) {
		// Called by check_project_and_proceed in set_update_items button, and validate_project function
		
		// 1. If the admin disabled the feature, immediately return false
		if (typeof PROJECT_AUTOMATION_DISABLED !== 'undefined' && PROJECT_AUTOMATION_DISABLED) {
			return false;
		}
		
		// 2. If the item is in the settings child table, immediately return true
		if (typeof PROJECT_ITEMS !== 'undefined' && PROJECT_ITEMS.includes(item.item_code)) {
			return true;
		}
		
		// 3. New logic: Check if the INDIVIDUAL ITEM's amount meets the threshold
		// Using item.amount (which is qty * rate for that specific row)
		let item_amount = item.amount || ((item.qty || 0) * (item.rate || 0)) || 0;
		
		return item_amount >= PROJECT_THRESHOLD;
	}

	function set_company_address_from_branch(frm) {
		if (frm.doc.docstatus === 1) {
			return;
		}

		if (!frm.doc.branch) {
			frm.set_value("company_address", "");
			frm.set_value("company_address_display", "");
			return;
		}

		frappe.db.get_value("Branch", frm.doc.branch, "custom_address", (r) => {
			if (r && r.custom_address) {
				frm.set_value("company_address", r.custom_address);
			} else {
				frm.set_value("company_address", "");
				frm.set_value("company_address_display", "");
			}
		});
	}

})();
