from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"
    x_consolidate_company_code = fields.Char(
        string="Company Code for Consolidate Invoices",
        help="This code will be prefixed to the invoice number when generating a consolidated invoice. It's used to identify the company in the invoice sequence.",
    )
