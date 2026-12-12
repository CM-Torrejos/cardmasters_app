"""Retire the metadata only. Keep historical column contents and existing batch identities."""
import json
import re

import frappe

OLD = "custom_item_specifics"
FIELDS = {"Sales Order Item", "Material Request Item", "Quotation Item", "Delivery Note Item",
          "Job Card", "Work Order", "Work Order Item", "Stock Entry Detail"}


def preserve_batches():
    # Some historical batches are shared by several rows. The batch itself cannot store
    # all these links. Freeze only verified matches, never rename or reassign inventory.
    if not frappe.db.has_column("Sales Order Item", OLD):
        return
    frappe.db.sql_ddl("""CREATE TABLE IF NOT EXISTS `__CardmastersLegacyBatch` (
        sales_order_item varchar(140) PRIMARY KEY, sales_order varchar(140) NOT NULL,
        batch varchar(140) NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""")
    frappe.cache.delete_value("db_tables")
    for column in ("name", "batch_id"):
        frappe.db.sql(f"""INSERT INTO `__CardmastersLegacyBatch` (sales_order_item,sales_order,batch)
            SELECT i.name,i.parent,MIN(b.name)
              FROM `tabSales Order Item` i JOIN `tabBatch` b
                ON b.{column}=LEFT(CONCAT(i.parent,' - ',i.item_code,':',
                    REGEXP_REPLACE(COALESCE(i.custom_item_specifics,''),'^[[:space:]]+|[[:space:]]+$','')),100)
               AND b.item=i.item_code
              LEFT JOIN `__CardmastersLegacyBatch` l ON l.sales_order_item=i.name
             WHERE l.sales_order_item IS NULL
             GROUP BY i.name,i.parent HAVING COUNT(*)=1""")


def clean_config(value):
    """Remove the field from saved columns, widths, filters, grids and print layouts."""
    if isinstance(value, dict):
        return {k: clean_config(v) for k, v in value.items() if k.split(":")[-1] != OLD}
    if isinstance(value, list):
        def retired(entry):
            if isinstance(entry, dict):
                return entry.get("fieldname") == OLD
            if isinstance(entry, list):
                return OLD in entry[:2]
            return entry == OLD
        return [clean_config(entry) for entry in value if not retired(entry)]
    return value


def clean_html(html):
    html = re.sub(r"(?is)<tr\b[^>]*>\s*<td[^>]*>\s*ITEM SPECIFICS\s*</td>\s*"
                  r"<td[^>]*>\s*{{\s*doc\.custom_item_specifics\s*}}\s*</td>\s*</tr>", "", html)
    if re.search(r"(?i)<th[^>]*>\s*PARTICULARS\s*</th>", html):
        html = re.sub(r"(?i)<th[^>]*>\s*ITEM SPECIFICS\s*</th>\s*", "", html)
        html = re.sub(r"(?i)<td[^>]*>\s*{{\s*row\.custom_item_specifics\s*}}\s*</td>\s*", "", html)
    # Older purchasing templates already print particulars under the old heading.
    return re.sub(r"(?i)ITEM SPECIFICS", "PARTICULARS", html).replace(OLD, "custom_particulars")


def clean_query(query):
    return re.sub(r'(?im)^[ \t]*(?:\w+\.)?custom_item_specifics(?:[ \t]+AS[ \t]+"[^"]*")?,[ \t]*\r?\n', "", query)


def update_layouts():
    for dt, field, transform in (
        ("Report", "query", clean_query), ("Print Format", "html", clean_html),
        ("Report", "json", None), ("Print Format", "format_data", None),
        ("Property Setter", "value", None)
    ):
        filters = {field: ["like", "%item_specifics%"]}
        if dt == "Property Setter":
            filters["property"] = "field_order"
        for row in frappe.get_all(dt, filters=filters, fields=["name", field]):
            original = row[field]
            if not re.search(r"item[ _]specifics", original, re.I):
                continue
            value = transform(original) if transform else json.dumps(clean_config(json.loads(original)))
            if OLD in value:
                frappe.throw(f"Review the retired field in {dt} {row.name} ({field}).")
            if value != original:
                frappe.db.set_value(dt, row.name, field, value)
                frappe.clear_document_cache(dt, row.name)

    for dt, user, data in frappe.db.sql(
        "SELECT doctype,user,data FROM `__UserSettings` WHERE data LIKE %s", ("%custom_item_specifics%",)
    ):
        key = f"{dt}::{user}"
        latest = frappe.cache.hget("_user_settings", key) or data
        cleaned = json.dumps(clean_config(json.loads(latest)))
        frappe.db.sql("UPDATE `__UserSettings` SET data=%s WHERE doctype=%s AND user=%s", (cleaned, dt, user))
        frappe.cache.hset("_user_settings", key, cleaned)


def execute():
    preserve_batches()
    update_layouts()
    for field in frappe.get_all("Custom Field", filters={"fieldname": OLD, "dt": ["in", list(FIELDS)]},
                                fields=["name", "dt", "insert_after"]):
        for child in frappe.get_all("Custom Field", filters={"dt": field.dt, "insert_after": OLD}, pluck="name"):
            frappe.db.set_value("Custom Field", child, "insert_after", field.insert_after)
        frappe.delete_doc("Custom Field", field.name, ignore_permissions=True)
        frappe.clear_cache(doctype=field.dt)
        if field.dt.endswith(" Item"):
            frappe.clear_cache(doctype=field.dt.removesuffix(" Item"))
    frappe.clear_cache(doctype="Stock Entry")
