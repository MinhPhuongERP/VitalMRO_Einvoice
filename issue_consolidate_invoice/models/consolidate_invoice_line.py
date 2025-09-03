from odoo import _, api, fields, models


class ConsolidateInvoiceLine(models.Model):
    _name = "consolidate.invoice.line"
    _description = "Model hold the item line of the consolidate invoice"

    price_unit = fields.Float(string="Unit Price")

    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        required=True,
        default=lambda self: self.env.company.currency_id,
    )

    invoice_id = fields.Many2one("consolidate.invoice", string="Invoice")
    classification_code = fields.Char(string="Classification Code", default="004")
    description = fields.Char(string="Desciption")
    quantity = fields.Char(string="Quantity")
    discount = fields.Float(string="Disc")

    price_subtotal = fields.Monetary(string="Subtotal")

    tax_rate = fields.Float(string="Tax rate %")

    tax_amount = fields.Float(string="Tax amount")

    price_total = fields.Monetary(string="Total (incl Tax)")

    x_sale_tax_amount = fields.Float(string="Sale Tax Amount")
    x_service_tax_amount = fields.Float(string="Service Tax Amount")
    x_tourism_tax_amount = fields.Float(string="Tourism Tax Amount")
    x_high_value_goods_tax_amount = fields.Float(string="High Value Goods Tax Amount")
    x_low_value_goods_tax_amount = fields.Float(string="Low Value Goods Tax Amount")
    x_not_applicaple_tax_amount = fields.Float(string="Not Applicable Tax Amount")
    x_tax_exemtion_amount = fields.Float(string="Tax Exemtion Amount")
