import frappe

def get_artist_query(user, _doctype=None):
    # Read the session variable we set in the JS callback
    artist = frappe.cache().get_value(f"search_artist_{user}")
    
    if artist:
        safe_val = frappe.db.escape(artist)
        # Inject the OR condition
        return f"(artist = {safe_val} OR artist_2 = {safe_val} OR artist_3 = {safe_val})"
    
    return ""

@frappe.whitelist()
def set_search_session(artist):
    # Update the cache
    frappe.cache().set_value(f"search_artist_{frappe.session.user}", artist)

@frappe.whitelist()
def get_first_rows(names: str | list[str], fields: str | list[str]):
    """Return the first selected link for each readable Artist Card and table field."""
    names = frappe.parse_json(names)
    fields = frappe.parse_json(fields)
    if not all(isinstance(items, list) and all(isinstance(item, str) for item in items)
               for items in (names, fields)):
        frappe.throw(frappe._("Expected lists of document names and field names."))

    if not names or not fields:
        return {}

    parenttype = "Artist Card"
    visible = frappe.get_list(
        parenttype, filters={"name": ["in", names]}, pluck="name", limit_page_length=0
    )
    if not visible:
        return {}

    meta = frappe.get_meta(parenttype)
    levels = meta.get_permlevel_access(permission_type="read")
    result = {}
    for fieldname in dict.fromkeys(fields):
        field = meta.get_field(fieldname)
        if not field or field.fieldtype != "Table MultiSelect" or (field.permlevel and field.permlevel not in levels):
            continue
        child = frappe.get_meta(field.options)
        link = next((df for df in child.fields if df.fieldtype == "Link"), None)
        if not link or link.fieldname not in child.get_permitted_fieldnames(parenttype=parenttype):
            continue

        rows = frappe.get_all(
            child.name,
            filters={"parenttype": parenttype, "parentfield": fieldname, "parent": ["in", visible]},
            fields=["parent", link.fieldname],
            order_by="idx asc, name asc",
        )
        for row in rows:
            result.setdefault(row.parent, {}).setdefault(fieldname, row.get(link.fieldname))
    return result
