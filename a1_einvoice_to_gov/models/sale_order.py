from itertools import groupby

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class SaleOrder(models.Model):
    _inherit = "sale.order"

    x_is_pos_order = fields.Boolean(string="Is POS Order", default=False)
    pos_order_id = fields.Many2one("pos.order", string="POS Order")

    def action_cancel(self):
        res = super(SaleOrder, self).action_cancel()
        for so in self:
            einvoice_exist = so.invoice_ids.filtered(
                lambda r: r.x_einvoice_state in ["submit", "valid"]
            )
        if len(einvoice_exist) > 0:
            raise UserError(
                _(
                    """You can not cancel this order because it has already been generated E-Invoice.
                        First, please cancel the generated E-Invoice."""
                )
            )
        return res
