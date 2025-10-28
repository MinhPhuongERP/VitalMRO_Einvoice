# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import api, fields, models

from odoo.exceptions import ValidationError


class A1EinvoiceConfigIndustryClassification(models.Model):
    """
    These codes are required by the API. They represent the industry classifications that are used in Malaysia.
    As defined in the list of MSIC codes allowed here: https://sdk.myinvois.hasil.gov.my/codes/msic-codes/

    Made a model as the list of codes would be too long for a selection field, yet it is easier to provide users with
    the list than expect them to find and then enter both name and code manually.
    """

    _name = "a1_einvoice_config.industry_classification"
    _description = "Malaysian Industry Classification"

    # ------------------
    # Fields declaration
    # ------------------

    code = fields.Char(required=True)
    name = fields.Char(required=True)

    # --------------------------------
    # Compute, inverse, search methods
    # --------------------------------

    @api.depends("code")
    def _compute_display_name(self):
        for classification in self:
            classification.display_name = f"{classification.code} {classification.name}"


    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100):
        args = args or []
        domain = []
        if name:
            # 支持通过 name 或 email 搜索
            domain = ['|', ('name', operator, name), ('code', operator, name)]
        records = self.search(domain + args, limit=limit)
        return records.name_get()

    @api.constrains('code')
    def _check_code_unique(self):
        for record in self:
            if record.code:
                dup = self.search([('code', '=', record.code), ('id', '!=', record.id)], limit=1)
                if dup:
                    raise ValidationError("Code %s 已存在，必须唯一！" % record.code)