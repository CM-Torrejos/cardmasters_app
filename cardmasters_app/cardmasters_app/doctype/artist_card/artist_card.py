# Copyright (c) 2025, Shan Torrejos and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime, nowtime

class ArtistCard(Document):
	def __setup__(self):
		# Resolve the source before applying the clock default on insert.
		self.dont_update_if_missing.append("delivery_time")
		if self.get("__unsaved") and not (self.get("sales_order") or self.get("material_request")):
			# frappe.new_doc() builds an unlinked template with a clock time already set.
			self.flags.initial_delivery_time = self.get("delivery_time")

	def before_insert(self):
		if self.sales_order:
			schedule = frappe.db.get_value(
				"Sales Order", self.sales_order, ["delivery_date", "custom_delivery_time"]
			)
			if not schedule:
				return
			date, time = schedule
			if self.delivery_time in (None, "") or self.delivery_time == self.flags.initial_delivery_time:
				self.delivery_time = time
		else:
			if self.delivery_time in (None, ""):
				self.delivery_time = nowtime()
			if not self.material_request:
				return
			date = frappe.db.get_value("Material Request", self.material_request, "schedule_date")

		if not self.delivery_date:
			self.delivery_date = date

	def validate(self):
		# List sorting runs on the parent table before pagination.
		self.first_artist = self.artists[0].artist if self.artists else None

		# Automatically close active timer if the workflow state is transitioning
		if not self.is_new() and self.has_value_changed("workflow_state"):
			self.close_running_timer()

		# Always ensure total time is accurate
		self.calculate_total_time()

	def close_running_timer(self):
		if not self.timesheet:
			return

		last_row = self.timesheet[-1]

		# Only close if from_time is set and to_time is still empty (timer currently running)
		if last_row.from_time and not last_row.to_time:
			now = now_datetime()
			last_row.to_time = now

			# Calculate difference using datetime objects
			from_time = get_datetime(last_row.from_time)
			seconds = (now - from_time).total_seconds()
			last_row.time_in_minutes = round(seconds / 60.0, 2)

	def calculate_total_time(self):
		"""
		Sums 'time_in_minutes' across all timesheet rows.
		"""
		total = sum((row.time_in_minutes or 0) for row in (self.timesheet or []))
		self.finished_total_time = round(total, 2)

