import re

from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    x_original_consolidate = fields.Many2many(
        "consolidate.invoice",
        string="Consolidate invoice",
        readonly=True,
    )

    def action_post(self):
        res = super().action_post()
        for record in self:
            if record.x_original_consolidate:
                original_consolidate_invoices = self.env["consolidate.invoice"].browse(
                    record.x_original_consolidate
                )
                for original_consolidate_invoice in original_consolidate_invoices:
                    original_consolidate_invoice.id._calculate_lines_data()
        return res
