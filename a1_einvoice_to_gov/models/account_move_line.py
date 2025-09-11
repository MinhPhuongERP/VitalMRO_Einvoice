from odoo import api, fields, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    x_classification_code = fields.Char(
        string="Classification Code", compute="_compute_classification_code", store=True
    )
    x_sale_tax_amount = fields.Float(string="Sale Tax Amount")
    x_service_tax_amount = fields.Float(string="Service Tax Amount")
    x_tourism_tax_amount = fields.Float(string="Tourism Tax Amount")
    x_high_value_goods_tax_amount = fields.Float(string="High Value Goods Tax Amount")
    x_low_value_goods_tax_amount = fields.Float(string="Low Value Goods Tax Amount")
    x_not_applicaple_tax_amount = fields.Float(string="Not Applicable Tax Amount")
    x_tax_exemtion_amount = fields.Float(string="Tax Exemtion Amount")


    @api.depends("move_id.partner_id", "product_id")
    def _compute_classification_code(self):
        for record in self:
            partner_id = record.move_id.partner_id
            if partner_id and record.product_id:
                if partner_id.country_id.code == "MY":
                    record.x_classification_code = record.product_id.product_tmpl_id.classification_code

                else:
                    record.x_classification_code = record.product_id.product_tmpl_id.foreign_classification_code

            else:
                record.x_classification_code = ""

