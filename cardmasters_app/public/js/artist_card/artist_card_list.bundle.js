import ListSettings from "frappe/public/js/frappe/list/list_settings";

const is_multiselect = (df) => df?.fieldtype === "Table MultiSelect";

// ListView validates saved filters before its onload hook runs. Its default
// validator checks parent field names, but Artists is filtered by its child link.
const validate_filters = frappe.views.ListView.prototype.validate_filters;
frappe.views.ListView.prototype.validate_filters = function (filters) {
    if (this.doctype !== "Artist Card" || this.view_name !== "List") {
        return validate_filters.call(this, filters);
    }

    const artists = this.meta.fields.find((df) => df.fieldname === "artists");
    if (!is_multiselect(artists) || !frappe.perm.has_perm(this.doctype, artists.permlevel, "read")) {
        return validate_filters.call(this, filters);
    }

    const artist_filters = filters.filter(([doctype, field]) => doctype === artists.options && field === "artist");
    if (!artist_filters.length) return validate_filters.call(this, filters);

    const accepted = new Set(artist_filters);
    for (const filter of validate_filters.call(this, filters.filter((f) => !accepted.has(f)))) {
        accepted.add(filter);
    }
    return filters.filter((f) => accepted.has(f));
};

function setup_multiselect_columns(listview) {
    const artists = listview.meta.fields.find((df) => df.fieldname === "artists");
    const selector = listview.sort_selector;
    const can_sort_artists = selector && is_multiselect(artists) &&
        frappe.perm.has_perm(listview.doctype, artists.permlevel, "read") &&
        listview.meta.fields.some((df) => df.fieldname === "first_artist" &&
            frappe.perm.has_perm(listview.doctype, df.permlevel, "read"));

    if (can_sort_artists) {
        selector.args.options.push({ fieldname: "first_artist", label: artists.label });
        if (selector.sort_by === "first_artist") selector.args.sort_by_label = artists.label;
        selector.make();
        listview._add_field("first_artist");
    }

    // Give only the settings dialog a scalar representation for its field picker.
    listview.show_list_settings = function () {
        const fields = this.meta.fields.map((df) =>
            is_multiselect(df) && frappe.perm.has_perm(this.doctype, df.permlevel, "read")
                ? { ...df, fieldtype: "Data" }
                : df
        );
        new ListSettings({
            listview: this,
            doctype: this.doctype,
            settings: this.list_view_settings,
            meta: { ...this.meta, fields },
        });
    };

    const native_fields = listview.get_fields_in_list_view;
    listview.get_fields_in_list_view = function () {
        return native_fields.call(this).concat(this.meta.fields.filter((df) =>
            is_multiselect(df) && df.in_list_view &&
            frappe.perm.has_perm(this.doctype, df.permlevel, "read")
        ));
    };

    // Child tables have no parent database column to select or sort by.
    const add_field = listview._add_field;
    listview._add_field = function (field, doctype) {
        if (!is_multiselect(typeof field === "string" ? this.meta.fields.find((df) => df.fieldname === field) : field)) {
            add_field.call(this, field, doctype);
        }
    };
    const header = listview.render_header;
    listview.render_header = function (...args) {
        header.apply(this, args);
        for (const { df } of this.columns.filter((col) => is_multiselect(col.df))) {
            const cell = this.$result.find(`[data-sort-by="${df.fieldname}"]`);
            if (can_sort_artists && df.fieldname === "artists") {
                cell.attr("data-sort-by", "first_artist");
            } else {
                cell.removeAttr("data-sort-by title");
            }
        }
    };

    const column_html = listview.get_column_html;
    listview.get_column_html = function (col, doc) {
        if (!is_multiselect(col.df)) return column_html.call(this, col, doc);
        const name = frappe.utils.escape_html(doc.name);
        return `<div class="list-row-col ellipsis hidden-xs" data-card="${name}" data-first-row="${col.df.fieldname}"></div>`;
    };

    const render_list = listview.render_list;
    listview.render_list = function () {
        render_list.call(this);
        const cells = this.$result.find("[data-first-row]").toArray();
        if (!cells.length) return;

        frappe.xcall("cardmasters_app.cardmasters_app.api.artist_card.artist_filter_listview.get_first_rows", {
            names: [...new Set(cells.map((cell) => cell.dataset.card))],
            fields: [...new Set(cells.map((cell) => cell.dataset.firstRow))],
        }).then((rows) => {
            for (const cell of cells) {
                cell.textContent = rows[cell.dataset.card]?.[cell.dataset.firstRow] || "";
            }
        });
    };

    listview.setup_columns();
    listview.render_header(true);
}

frappe.listview_settings["Artist Card"] = {
    onload: function(listview) {
        if (listview.view_name === "List") {
            setup_multiselect_columns(listview);
        }

        // Initialize a tracker for the last synced value
        listview.last_synced_artist = null;

        const original_get_args = listview.get_args;
        
        listview.get_args = function() {
            let args = original_get_args.call(this);

            // Find the filter
            let custom_filter = args.filters.find(f => f[1] === "any_artist_search");
            let artist_value = custom_filter ? custom_filter[3] : "";

            // Only call the server if the value changed
            // This prevents the API call on simple actions like Sorting or Pagination
            if (listview.last_synced_artist !== artist_value) {
                frappe.call({
                    method: "cardmasters_app.cardmasters_app.api.artist_card.artist_filter_listview.set_search_session",
                    args: { artist: artist_value },
                    async: false, // Blocking call is necessary here
                    freeze: false
                });

                // Update our tracker
                listview.last_synced_artist = artist_value;
            }

            // SCRUB the filter so the DB doesn't see it
            args.filters = args.filters.filter(f => f[1] !== "any_artist_search");

            return args;
        };
    }
};
