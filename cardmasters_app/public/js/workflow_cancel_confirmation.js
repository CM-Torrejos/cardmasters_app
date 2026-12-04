(() => {
	function cancellation_states(doctype) {
		return new Set(
			frappe.workflow.workflows[doctype].states
				.filter((state) => Number(state.doc_status) === 2)
				.map((state) => state.state)
		);
	}

	// Keep the confirmation ahead of Frappe's form freeze and workflow hooks.
	frappe.ui.form.States.prototype.show_actions = function () {
		const frm = this.frm;
		if (frm.doc.__unsaved === 1) return;

		frappe.workflow.get_transitions(frm.doc).then((transitions) => {
			const cancelled = cancellation_states(frm.doctype);
			// Frappe applies the last eligible transition with the requested action name.
			const destinations = new Map(transitions.map(({ action, next_state }) => [action, next_state]));

			frm.page.clear_actions_menu();
			let added = false;
			for (const transition of transitions) {
				const { action } = transition;
				const user = frappe.session.user;
				const has_approval_access =
					user === "Administrator" || transition.allow_self_approval || user !== frm.doc.owner;
				if (!frappe.user_roles.includes(transition.allowed) || !has_approval_access) continue;

				added = true;
				frm.page.add_action_item(__(action), () => {
					const current_doc = frm.doc;
					const apply = async () => {
						if (frm.doc !== current_doc) return;

						frappe.dom.freeze();
						frm.selected_workflow_action = action;
						try {
							if (!frappe.ui.form.check_mandatory(frm)) return;
							await frm.script_manager.trigger("before_workflow_action");
							const doc = await frappe.xcall("frappe.model.workflow.apply_workflow", {
								doc: frm.doc,
								action,
							});
							frappe.model.sync(doc);
							frm.refresh();
							frm.selected_workflow_action = null;
							frm.script_manager.trigger("after_workflow_action");
						} finally {
							frm.selected_workflow_action = null;
							frappe.dom.unfreeze();
						}
					};

					if (Number(current_doc.docstatus) === 1 && cancelled.has(destinations.get(action))) {
						frappe.confirm(__("Are you sure you want to cancel this document?"), apply);
					} else {
						return apply();
					}
				});
			}
			this.setup_btn(added);
		});
	};

	const get_workflow_action_menu_items = frappe.views.ListView.prototype.get_workflow_action_menu_items;
	frappe.views.ListView.prototype.get_workflow_action_menu_items = function () {
		const items = get_workflow_action_menu_items.call(this);
		if (!items.length) return items;

		const cancelled = cancellation_states(this.doctype);
		const cancelling_actions = new Set(
			frappe.workflow.get_all_transitions(this.doctype)
				.filter((transition) => cancelled.has(transition.next_state))
				.map((transition) => transition.action)
		);

		for (const item of items) {
			if (!cancelling_actions.has(item.name)) continue;

			const apply = item.action;
			item.action = async () => {
				const docnames = this.get_checked_items(true);
				const requires_confirmation = await frappe.xcall(
					"cardmasters_app.cardmasters_app.api.workflow.requires_cancel_confirmation",
					{ doctype: this.doctype, docnames, action: item.name }
				);
				const apply_to_same_selection = () => {
					const current = this.get_checked_items(true);
					if (current.length === docnames.length && docnames.every((name) => current.includes(name))) {
						apply();
					}
				};

				if (requires_confirmation) {
					frappe.confirm(
						__("Are you sure you want to cancel the documents affected by this action?"),
						apply_to_same_selection
					);
				} else {
					apply_to_same_selection();
				}
			};
		}
		return items;
	};
})();
