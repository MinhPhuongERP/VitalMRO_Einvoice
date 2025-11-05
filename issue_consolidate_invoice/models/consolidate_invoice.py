import base64
import json
import re
import time
from datetime import date, datetime, timedelta
from hashlib import sha256
from itertools import islice

import requests
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ...a1_einvoice_config.utils.const_params import api_url, share_url
from ...a1_einvoice_to_gov.ultils.country_code_map import COUNTRY_CODE_MAP
from ...a1_einvoice_to_gov.wizard.adjustment_invoice import AdjustmentInvoice


def document_hash_sha256(base64_str):
    decode_base64 = base64.b64decode(base64_str)
    # Decode Base64
    # Encode the hash in base64
    sha256_hash = sha256(decode_base64).hexdigest()
    return sha256_hash


def base64_encode_json(json_str):
    json_bytes = json_str.encode("utf-8")
    return base64.b64encode(json_bytes)


class ConsolidateInvoice(models.Model):
    _name = "consolidate.invoice"
    _description = "this model will save records that combine invoice and bill together to one single invoice"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(
        string="Consolidate Invoice Name",
        readonly=True,
        copy=False,
        default="New",
    )

    partner_id = fields.Many2one(
        "res.partner",
        string="Customer/Vendor",
        readonly=True,
        default=lambda self: self.env["res.partner"]
        .search([("name", "=", "General Public")], limit=1)
        .id,
    )

    x_date = fields.Date(string="Invoice/Bill Date", default=fields.Date.context_today, required=1)
    x_type = fields.Selection(
        [
            ("out_invoice", "Customer Invoice"),
            ("in_invoice", "Vendor Bill"),
            ("self-bill-refund-note", "Self-billed Refund Note"),
            ("self-bill-credit-note", "Self-billed Credit Note"),
            ("self-bill-debit-note", "Self-billed Debit Note"),
            ("refund-note", "Refund"),
            ("debit-note", "Debit Note"),
            ("credit-note", "Credit Note"),
            # ("bulk-credit-note", "Bulk Credit Note"),
        ],
        string="Consolidate Type",
        required=1,
        default="credit-note",
    )
    x_original_consolidate = fields.Many2one(
        'consolidate.invoice',
        string="Original Consolidated Invoice",
        domain= [("x_submission_uid", "!=", ""),("x_einvoice_state", "=", "valid")],
    )

    x_source_invoices_for_adjustment = fields.Many2many(
        'account.move',
        'consolidate_invoice_original_rel',
        'consolidate_invoice_id',
        'original_move_id',
        domain=[
            ('x_submission_uid', '!=', ''),
            ('x_einvoice_state', '=', 'valid'),
            ('move_type', '=', 'out_invoice'),
            ('x_type', 'not in', [
                'self-bill-refund-note', 'self-bill-credit-note',
                'self-bill-debit-note', 'refund-note',
                'debit-note', 'credit-note'
            ])
        ],
        string="Source Invoices for Adjustment",
        help="Invoices used as the basis to auto-generate credit, debit or refund notes."
    )



    x_recall_times = fields.Integer("Recall Times", default=0)
    x_manual_check = fields.Boolean("Manual Check", default=False)
    e_invoice_type_code = fields.Selection(
        [
            ("01", "Invoice"),
            ("11", "Self-billed Invoice"),
        ],
        default="01",
        string="E-Invoice Type Code",
        tracking=True,
        track_visibility="onchange",
    )
    x_cancel_reason = fields.Char("Cancel E-Invoice Reason")

    company_id = fields.Many2one(
        "res.company", string="Company", default=lambda self: self.env.company
    )

    x_display_tax_exemption_reason = fields.Boolean(
        string="Display Tax Exemption Reason",
        export_string_translation=False,
    )
    x_invoice_lines_data = fields.Char()
    x_custom_form_reference = fields.Char(
        string="Customs Form Reference Number",
        help="Reference Number of Customs Form No.1, 9, etc.",
    )
    x_manual_check = fields.Boolean("Manual Check", default=False)
    x_my_einvoice_longid = fields.Char(string="LongId")
    x_my_einvoice_link_to_portal = fields.Char(string="Link to portal")
    x_client_provided_link = fields.Char(string="Client Provided Link")
    x_validation_time = fields.Datetime(
        string="Validation Time",
        copy=False,
        readonly=True,
        export_string_translation=False,
    )

    x_submission_uid = fields.Char(
        string="Submission UID",
        help="Unique ID assigned to a batch of invoices when sent to MyInvois.",
        copy=False,
        readonly=True,
    )
    x_einvoice_state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submit", "Submitted"),
            ("valid", "Valid"),
            ("invalid", "Invalid"),
            ("cancel", "Cancelled"),
        ],
        string="MyInvois State",
        default="draft",
        copy=False,
        readonly=True,
        tracking=True,
        help="""
            Status of the invoice:
            - Draft: Initial state, not yet submitted.
            - Submitted: Sent to MyInvois but not yet validated.
            - Valid: e-invoice has been reviewed and accepted.
            - Invalid: e-invoice was reviewed and rejected.
            - Cancelled: The e-invoice was cancelled.
        """,
    )
    x_consolidate_line_ids = fields.One2many(
        "consolidate.invoice.line", "invoice_id", string="Adjustment Consolidate Lines"
    )
    x_is_end_of_month_consolidate = fields.Boolean()
    move_invoice_ids = fields.Many2many(
        "account.move",
        "consolidate_invoice_move_invoice_rel",  # <-- relation table name
        "consolidate_id",
        "move_id",
        string="Invoices"
    )

    move_bill_ids = fields.Many2many(
        "account.move",
        "consolidate_invoice_move_bill_rel",  # <-- different relation table
        "consolidate_id",
        "move_id",
        string="Bills"
    )

    adjustment_move_ids = fields.Many2many(
        "account.move",
        "consolidate_invoice_adjustment_move_rel",  # <-- third relation
        "consolidate_id",
        "move_id",
        string="Adjustment Moves"
    )
    move_ids = fields.Many2many(
        "account.move",
        string="Invoices Line",
    )
    x_exemption_reason = fields.Char(
        string="Tax Exemption Reason",
        help="Buyer’s sales tax exemption certificate number, special exemption as per gazette orders, etc.\n"
        "Only applicable if you are using a tax with a type 'Exempt'.",
    )

    x_classification_code = fields.Char(
        string="Classification", default="(004) Consolidated e-Invoice", readonly=True
    )

    x_description = fields.Char(string="Description", store=True, readonly=True)

    quantity = fields.Float(string="Quantity", default=1, readonly=True)

    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        required=True,
        default=lambda self: self.env.company.currency_id,
    )
    consolidate_tax_amount = fields.Float(string="Consolidate Invoice total tax amount")
    consolidate_subtotal = fields.Float(string="Consolidate Invoice subtotal")
    consolidate_price = fields.Float(string="Consolidate Invoice total price")
    x_sale_tax_amount = fields.Float(string="Sale Tax Amount", default=0)
    x_service_tax_amount = fields.Float(string="Service Tax Amount", default=0)
    x_tourism_tax_amount = fields.Float(string="Tourism Tax Amount", default=0)
    x_high_value_goods_tax_amount = fields.Float(
        string="High Value Goods Tax Amount", default=0
    )
    x_low_value_goods_tax_amount = fields.Float(
        string="Low Value Goods Tax Amount", default=0
    )
    x_not_applicaple_tax_amount = fields.Float(
        string="Not Applicable Tax Amount", default=0
    )
    x_tax_exemtion_amount = fields.Float(string="Tax Exemtion Amount", default=0)

    def action_create_invoice(self, move_id):
        defaults = {
            "invoice_date": fields.Date.context_today(self),
            "journal_id": move_id.journal_id.id,
            "move_type" : "out_refund",
            "e_invoice_type_code" : "02",
            "x_type" : "credit-note",
            "reversed_entry_id" : move_id.id,
            "x_submission_uid" : "",
            "x_original_consolidate" : self,
        }
        # use Odoo's built-in reverse helper to invert lines and balance the move
        reversed_moves = move_id._reverse_moves(default_values_list=[defaults])
        new_move = reversed_moves and reversed_moves[0]

    def action_create_bulk_adjustment_invoice(self):
        for rec in self:
            self.action_create_invoice(rec.x_source_invoices_for_adjustment[0])

    @api.model
    def default_get(self, fields):
        res = super().default_get(fields)
        # Example: Use first source invoice's partner if available in context
        source_invoice_ids = self.env.context.get('default_x_source_invoices_for_adjustment')
        if source_invoice_ids:
            first_invoice = self.env['account.move'].browse(source_invoice_ids[0])
            res['partner_id'] = first_invoice.partner_id.id
        return res

    def cron_generate_monthly_consolidated_invoices(self):
        companies = companies = self.env["res.company"].search([])
        for company in companies:
            api_config_id = self.env["api.myinvoice.config"].search(
                [("company_id", "=", company.id), ("is_active", "=", True)],
                limit=1,
            )

            if not api_config_id:
                continue

            # Search for e-invoices that meet the criteria
            today = date.today()
            first_day_this_month = today.replace(day=1)

            while True:
                move_over_ids = self.env['account.move'].search(
                    [
                        ("company_id", "=", company.id),
                        ("move_type", "=", "out_invoice" ),
                        ("e_invoice_type_code", "=", "01"),
                        ("x_einvoice_state", "=", "draft"),
                        ("state", "=", "posted"),
                        ("x_original_consolidate", "=", False),
                        ("invoice_date", ">=", first_day_this_month),
                    ], limit=100
                )
                if not move_over_ids:
                    break
                self.create({
                    'company_id': company.id,
                    'x_type': 'out_invoice',
                    'move_ids': [(6, 0, move_over_ids.ids)],
                    'x_is_end_of_month_consolidate': True
                })._calculate_lines_data()
    @api.onchange('move_invoice_ids')
    def _onchange_move_invoice_ids(self):
        self.x_consolidate_line_ids =  [(5, 0, 0)]
        if self.move_invoice_ids:
            self.move_ids = self.move_invoice_ids
            self.move_bill_ids = [(5, 0, 0)]  # Clears
            self.adjustment_move_ids = [(5, 0, 0)]

    @api.onchange('move_bill_ids')
    def _onchange_move_bill_ids(self):
        self.x_consolidate_line_ids =  [(5, 0, 0)]
        if self.move_bill_ids:
            self.move_ids = self.move_bill_ids
            self.move_invoice_ids = [(5, 0, 0)]
            self.adjustment_move_ids = [(5, 0, 0)]

    @api.onchange('adjustment_move_ids')
    def _onchange_adjustment_move_ids(self):
        self.x_consolidate_line_ids =  [(5, 0, 0)]
        if self.adjustment_move_ids:
            self.move_ids = self.adjustment_move_ids
            self.move_invoice_ids = [(5, 0, 0)]
            self.move_bill_ids = [(5, 0, 0)]

    @api.onchange('x_source_invoices_for_adjustment')
    def _onchange_original_invoice(self):
        for rec in self:
            default_partner_id = False
            for source_invoice in rec.x_source_invoices_for_adjustment:
                if not default_partner_id:
                    default_partner_id = source_invoice.partner_id.id
                    rec.partner_id = default_partner_id
                elif default_partner_id != source_invoice.partner_id.id:
                    raise ValidationError(
                        _(f"The customer on invoice {source_invoice.name} does not match the first source invoice. Please remove it.")
                    )
            for move in rec.move_ids:
                if move.reversed_entry_id.id not in rec.x_source_invoices_for_adjustment.ids: 
                    rec.move_ids = [(3, move.id)]
        self._calculate_lines_data()

    @api.onchange('x_original_consolidate', 'x_source_invoices_for_adjustment')
    def _onchange_original(self):
        for rec in self:
            if rec.x_original_consolidate:
                rec.move_ids = [(5, 0, 0)]
                orig_ids = rec.x_original_consolidate.move_ids.ids
                return {
                    'domain': {
                        'move_ids': [
                            '|',
                              ('reversed_entry_id', 'in', orig_ids),
                              ('debit_origin_id', 'in', orig_ids),
                        ]
                    }
                }
            else:
                return {'domain': {'move_ids': []}}

    @api.onchange("x_type")
    def _clear_move_ids(self):
        for rec in self:
            #clear all move ids 
            rec.move_ids = [(5, 0, 0)]
            rec.partner_id =self.env["res.partner"].search([("name", "=", "General Public")], limit = 1,)

    @api.onchange("move_ids")
    def _calculate_lines_data(self):
        for rec in self:
            for move_id in rec.move_ids:
                #check if moves have consolidated yet 
                a1_rec_original = rec.x_original_consolidate.id
                a1_move_original = move_id.x_original_consolidate.ids
                if move_id.x_original_consolidate != self and move_id.x_type in ['out_invoice', 'in_invoice']:
                    raise ValidationError(
                        _(f"Move {move_id.name} has been consolidated. Please remove it from your Move or remove the {move_id.name} move in the consolidate invoice")
                    )
        for record in self:
            # Remove consolidate line when move_ids change
            record.x_consolidate_line_ids =  [(5, 0, 0)]
            if record.move_ids:
                # Build consolidate_lines_data: an unsorted and unsequenced dictionary
                # Example:
                # {
                #     "0012": [1, 3, 2, 4],
                #     "0001": [1, 3, 2, 4],
                #     "0011": [1, 3, 2, 4],
                # }
                consolidate_lines_data = {}
                move_ids = record.move_ids.ids
                for move_id in move_ids:
                    move_info = self.env["account.move"].browse(move_id)
                    if move_info.state != 'posted':
                        continue
                    consolidate_lines_data[move_info.name] = move_info.invoice_line_ids.ids

                record.x_consolidate_line_ids = [(5, 0, 0)]
                lines_to_create = []
                # Initiate total_tax_amount, total_price_sub_total, total_price
                record.consolidate_tax_amount = 0
                record.consolidate_subtotal = 0
                record.consolidate_price = 0

                # Loops through sequence and create consolidate.invoice.line "virtual" records
                for sequence, move_ids in consolidate_lines_data.items():
                    consolidate_invoice_line_data = {
                        "description": "",
                        "discount": 0,
                        "tax_amount": 0,
                        "price_subtotal": 0,
                        "price_total": 0,
                        "price_unit": 0,
                        "tax_rate": 0,
                        "tax_rate": 0,
                        "x_sale_tax_amount": 0,
                        "x_service_tax_amount": 0,
                        "x_tourism_tax_amount": 0,
                        "x_high_value_goods_tax_amount": 0,
                        "x_low_value_goods_tax_amount": 0,
                        "x_not_applicaple_tax_amount": 0,
                        "x_tax_exemtion_amount": 0,
                    }
                    account_move_line_instance = self.env["account.move.line"]
                    for id in move_ids:
                        line_data = account_move_line_instance.search([("id", "=", id)], limit=1)
                        # line_data = account_move_line_instance.browse(id)
                        discounted_price_unit = line_data.price_unit * (
                            1 - (line_data.discount or 0.0) / 100.0
                        )

                        currency_code = line_data.currency_id.display_name
                        if currency_code != "MYR":
                            inverse_rate = line_data.move_id.currency_id.rate
                            line_price_unit = line_data.price_unit * inverse_rate
                            line_price_subtotal = line_data.price_subtotal* inverse_rate
                            line_price_total = line_data.price_total * inverse_rate
                        else: 
                            line_price_unit = line_data.price_unit
                            line_price_subtotal = line_data.price_subtotal
                            line_price_total = line_data.price_total

                        line_total_tax_amount = line_price_total - line_price_subtotal
                        line_discount_amount = (
                            line_price_unit
                            * line_data.quantity
                            * line_data.discount
                            / 100
                        )
                        taxes_data = line_data.tax_ids.compute_all(
                            price_unit=discounted_price_unit,
                            currency=line_data.move_id.currency_id,
                            quantity=line_data.quantity,
                            partner=line_data.partner_id,
                            product=line_data.product_id,
                            is_refund=line_data.move_id.move_type
                            in ("out_refund", "in_refund"),
                        )
                        # Calculate the ammount of every tax types and put it in the "virtual" line of "consolidate invoice line" model
                        for tax in taxes_data["taxes"]:
                            tax_data = self.env["account.tax"].browse(tax["id"])
                            tax_type = tax_data.x_my_tax_type
                            tax_amount = tax["amount"]
                            if tax_type == "01":
                                consolidate_invoice_line_data[
                                    "x_sale_tax_amount"
                                ] += tax_amount
                            elif tax_type == "02":
                                consolidate_invoice_line_data[
                                    "x_service_tax_amount"
                                ] += tax_amount
                            elif tax_type == "03":
                                consolidate_invoice_line_data[
                                    "x_tourism_tax_amount"
                                ] += tax_amount
                            elif tax_type == "04":
                                consolidate_invoice_line_data[
                                    "x_high_value_goods_tax_amount"
                                ] += tax_amount
                            elif tax_type == "05":
                                consolidate_invoice_line_data[
                                    "x_low_value_goods_tax_amount"
                                ] += tax_amount
                            elif tax_type == "06":
                                consolidate_invoice_line_data[
                                    "x_not_applicaple_tax_amount"
                                ] += tax_amount
                            elif tax_type == "E":
                                consolidate_invoice_line_data[
                                    "x_tax_exemtion_amount"
                                ] += tax_amount
                        # consolidate_invoice_line_data[""]
                        # pass line data to the "Virtual line"
                        consolidate_invoice_line_data["description"] = sequence
                        consolidate_invoice_line_data["quantity"] = 1
                        consolidate_invoice_line_data["tax_rate"] += (
                            line_total_tax_amount / line_price_subtotal * 100
                            if line_price_subtotal
                            else 0.0
                        )
                        consolidate_invoice_line_data[
                            "discount"
                        ] += line_discount_amount
                        consolidate_invoice_line_data[
                            "tax_amount"
                        ] += line_total_tax_amount

                        consolidate_invoice_line_data[
                            "price_unit"
                        ] += line_price_subtotal
                        consolidate_invoice_line_data[
                            "price_subtotal"
                        ] += line_price_subtotal
                        consolidate_invoice_line_data["price_total"] += line_price_total

                        """
                        After we show the consolidate lines data, we will calculate the total subtotal, total tax amount and total price of those lines
                        """
                        self.consolidate_price += line_price_total
                        self.consolidate_subtotal += line_price_subtotal
                        self.consolidate_tax_amount += line_total_tax_amount
                    consolidate_invoice_line_data["tax_rate"] = (
                        consolidate_invoice_line_data["tax_amount"]
                        / consolidate_invoice_line_data["price_subtotal"]
                        * 100
                        if consolidate_invoice_line_data["price_subtotal"]
                        else 0.0
                    )
                    lines_to_create.append((0, 0, consolidate_invoice_line_data))
                    # Create virtual line
                record.x_consolidate_line_ids = lines_to_create


    # @api.onchange("move_ids")
    # def _calculate_lines_data(self):
    #     for rec in self:
    #         for move_id in rec.move_ids:
    #             #check if moves have consolidated yet 
    #             a1_rec_original = rec.x_original_consolidate.id
    #             a1_move_original = move_id.x_original_consolidate.ids
    #             if move_id.x_original_consolidate != self and move_id.x_type in ['out_invoice', 'in_invoice']:
    #                 raise ValidationError(
    #                     _(f"Move {move_id.name} has been consolidated. Please remove it from your Move or remove the {move_id.name} move in the consolidate invoice")
    #                 )
    #
    #     for record in self:
    #         # Remove consolidate line when move_ids change
    #         record.x_consolidate_line_ids =  [(5, 0, 0)]
    #         if record.move_ids:
    #             # Build consolidate_lines_data: an unsorted and unsequenced dictionary
    #             # Example:
    #             # {
    #             #     "0012": [1, 3, 2, 4],
    #             #     "0001": [1, 3, 2, 4],
    #             #     "0011": [1, 3, 2, 4],
    #             # }
    #             consolidate_lines_data = {}
    #             move_ids = record.move_ids.ids
    #             for move_id in move_ids:
    #                 move_info = self.env["account.move"].browse(move_id)
    #                 if move_info.state != 'posted':
    #                     continue
    #
    #                 consolidate_lines_data[move_info.name[-3:]] = move_info.invoice_line_ids.ids
    #             # Sort the consolidate_lines_data by key (receipt_uuid), still unsequenced by line order
    #             # Example after sorting:
    #             # {
    #             #     "0001": [1, 3, 2, 4],
    #             #     "0011": [1, 3, 2, 4],
    #             #     "0012": [1, 3, 2, 4],
    #             # }
    #             sorted_consolidate_lines_data = {
    #                 key: consolidate_lines_data[key]
    #                 for key in sorted(consolidate_lines_data)
    #             }
    #
    #             # Get the keys of the consolidate_lines_data above and get it keys
    #             keys = list(sorted_consolidate_lines_data.keys())
    #             if keys == []:
    #                 return []
    #
    #             # Create a sequences for for the sorted key
    #             # Create sequences based on consecutive sorted keys (e.g. UUIDs like 0001, 0011, 0012, 0023,0024 will form a sequence)
    #             # The result will be a list of index ranges representing grouped keys, e.g. [[0], [1,2], [3, 4]]
    #             result = []
    #             x_start = int(keys[0])
    #             x_end = int(keys[0])
    #             x_start_key = 0
    #             x_end_key = 0
    #             key = 1
    #             for n in keys[1:]:
    #                 n = int(n)
    #                 if n == x_end + 1:
    #                     x_end_key = key
    #                     x_end = n
    #                 else:
    #                     if x_start == x_end:
    #                         result.append([x_start_key])
    #                     else:
    #                         result.append([x_start_key, x_end_key])
    #                     x_start = n
    #                     x_end = n
    #                     x_start_key = x_end_key = key
    #                 key += 1
    #             if x_start == x_end:
    #                 result.append([x_start_key])
    #             else:
    #                 result.append([x_start_key, x_end_key])
    #             consolidate_sequences = result
    #
    #             # now group the consolidate_lines_data that follow the consolidate_sequence that calculated above
    #             sequenced_dict = {}
    #             for sequence in consolidate_sequences:
    #                 start = sequence[0]
    #                 if len(sequence) > 1:
    #                     is_single_sequence = False
    #                     end = sequence[1]
    #                 else:
    #                     is_single_sequence = True
    #                     end = sequence[0]
    #                 # Slice the sorted_consolidate_lines_data to extract a sub-dictionary matching the current sequence range
    #                 # For example, if sequence = [0, 2], then:
    #                 # sliced_dict = {
    #                 #     "0000": [...],
    #                 #     "0001": [...],
    #                 #     "0002": [...],
    #                 # }
    #                 # sequence = [10,11], then:
    #                 # sliced_dict = {
    #                 #     "0010": [...],
    #                 #     "0011": [...],
    #                 # }
    #                 sliced_dict = dict(
    #                     islice(sorted_consolidate_lines_data.items(), start, end + 1)
    #                 )
    #                 sequenced_dict_value = []
    #                 if is_single_sequence:
    #                     sequence_key = str(next(iter(sliced_dict)))
    #                 else:
    #                     keys_list = list(sliced_dict.keys())
    #                     sequence_key = f"{keys_list[0]} - {keys_list[-1]}"
    #                 for key, list_value in sliced_dict.items():
    #                     for value in list_value:
    #                         sequenced_dict_value.append(value)
    #                 sequenced_dict[sequence_key] = sequenced_dict_value
    #
    #             # After we have sequenced dict that like this:
    #             # sequenced_dict = {"001-003": [1,2,3,4,5], "005": [3,41,8,4], "0012-0023": [3,4,62,23]}
    #             # Example:
    #             # sequenced_dict = {
    #             #     "001-003": [1, 2, 3, 4, 5],
    #             #     "005": [3, 41, 8, 4],
    #             #     "0012-0023": [3, 4, 62, 23],
    #             # }
    #             # Now, create virtual invoice lines — these are not saved to the database,
    #             # but used temporarily for display purposes only in the form view
    #             # Clear the existing "Virtual lines" of consolidate_invoice_line model
    #
    #             record.x_consolidate_line_ids = [(5, 0, 0)]
    #             lines_to_create = []
    #             # Initiate total_tax_amount, total_price_sub_total, total_price
    #             record.consolidate_tax_amount = 0
    #             record.consolidate_subtotal = 0
    #             record.consolidate_price = 0
    #
    #             # Loops through sequence and create consolidate.invoice.line "virtual" records
    #             for sequence, move_ids in sequenced_dict.items():
    #                 consolidate_invoice_line_data = {
    #                     "description": "",
    #                     "discount": 0,
    #                     "tax_amount": 0,
    #                     "price_subtotal": 0,
    #                     "price_total": 0,
    #                     "price_unit": 0,
    #                     "tax_rate": 0,
    #                     "tax_rate": 0,
    #                     "x_sale_tax_amount": 0,
    #                     "x_service_tax_amount": 0,
    #                     "x_tourism_tax_amount": 0,
    #                     "x_high_value_goods_tax_amount": 0,
    #                     "x_low_value_goods_tax_amount": 0,
    #                     "x_not_applicaple_tax_amount": 0,
    #                     "x_tax_exemtion_amount": 0,
    #                 }
    #                 account_move_line_instance = self.env["account.move.line"]
    #                 for id in move_ids:
    #                     line_data = account_move_line_instance.search([("id", "=", id)], limit=1)
    #                     # line_data = account_move_line_instance.browse(id)
    #                     discounted_price_unit = line_data.price_unit * (
    #                         1 - (line_data.discount or 0.0) / 100.0
    #                     )
    #
    #                     currency_code = line_data.currency_id.display_name
    #                     if currency_code != "MYR":
    #                         inverse_rate = line_data.move_id.currency_id.rate
    #                         line_price_unit = line_data.price_unit * inverse_rate
    #                         line_price_subtotal = line_data.price_subtotal* inverse_rate
    #                         line_price_total = line_data.price_total * inverse_rate
    #                     else: 
    #                         line_price_unit = line_data.price_unit
    #                         line_price_subtotal = line_data.price_subtotal
    #                         line_price_total = line_data.price_total
    #
    #                     line_total_tax_amount = line_price_total - line_price_subtotal
    #                     line_discount_amount = (
    #                         line_price_unit
    #                         * line_data.quantity
    #                         * line_data.discount
    #                         / 100
    #                     )
    #                     taxes_data = line_data.tax_ids.compute_all(
    #                         price_unit=discounted_price_unit,
    #                         currency=line_data.move_id.currency_id,
    #                         quantity=line_data.quantity,
    #                         partner=line_data.partner_id,
    #                         product=line_data.product_id,
    #                         is_refund=line_data.move_id.move_type
    #                         in ("out_refund", "in_refund"),
    #                     )
    #                     # Calculate the ammount of every tax types and put it in the "virtual" line of "consolidate invoice line" model
    #                     for tax in taxes_data["taxes"]:
    #                         tax_data = self.env["account.tax"].browse(tax["id"])
    #                         tax_type = tax_data.x_my_tax_type
    #                         tax_amount = tax["amount"]
    #                         if tax_type == "01":
    #                             consolidate_invoice_line_data[
    #                                 "x_sale_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "02":
    #                             consolidate_invoice_line_data[
    #                                 "x_service_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "03":
    #                             consolidate_invoice_line_data[
    #                                 "x_tourism_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "04":
    #                             consolidate_invoice_line_data[
    #                                 "x_high_value_goods_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "05":
    #                             consolidate_invoice_line_data[
    #                                 "x_low_value_goods_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "06":
    #                             consolidate_invoice_line_data[
    #                                 "x_not_applicaple_tax_amount"
    #                             ] += tax_amount
    #                         elif tax_type == "E":
    #                             consolidate_invoice_line_data[
    #                                 "x_tax_exemtion_amount"
    #                             ] += tax_amount
    #                     # consolidate_invoice_line_data[""]
    #                     # pass line data to the "Virtual line"
    #                     consolidate_invoice_line_data["description"] = sequence
    #                     consolidate_invoice_line_data["quantity"] = 1
    #                     consolidate_invoice_line_data["tax_rate"] += (
    #                         line_total_tax_amount / line_price_subtotal * 100
    #                         if line_price_subtotal
    #                         else 0.0
    #                     )
    #                     consolidate_invoice_line_data[
    #                         "discount"
    #                     ] += line_discount_amount
    #                     consolidate_invoice_line_data[
    #                         "tax_amount"
    #                     ] += line_total_tax_amount
    #
    #                     consolidate_invoice_line_data[
    #                         "price_unit"
    #                     ] += line_price_subtotal
    #                     consolidate_invoice_line_data[
    #                         "price_subtotal"
    #                     ] += line_price_subtotal
    #                     consolidate_invoice_line_data["price_total"] += line_price_total
    #
    #                     """
    #                     After we show the consolidate lines data, we will calculate the total subtotal, total tax amount and total price of those lines
    #                     """
    #                     self.consolidate_price += line_price_total
    #                     self.consolidate_subtotal += line_price_subtotal
    #                     self.consolidate_tax_amount += line_total_tax_amount
    #                 consolidate_invoice_line_data["tax_rate"] = (
    #                     consolidate_invoice_line_data["tax_amount"]
    #                     / consolidate_invoice_line_data["price_subtotal"]
    #                     * 100
    #                     if consolidate_invoice_line_data["price_subtotal"]
    #                     else 0.0
    #                 )
    #                 lines_to_create.append((0, 0, consolidate_invoice_line_data))
    #                 # Create virtual line
    #             record.x_consolidate_line_ids = lines_to_create

    @api.model
    def create(self, vals):
        record = super().create(vals)
        record._apply_sequence_number()
        return record

    def _apply_sequence_number(self):
        for record in self:
            sequence_code = {
                "bulk-credit-note": "adjustment.consolidate.credit.note.sequence",
                "self-bill-credit-note": "adjustment.consolidate.bill.credit.note.sequence",
                "self-bill-refund-note": "adjustment.consolidate.bill.credit.note.sequence",
                "self-bill-debit-note": "adjustment.consolidate.bill.debit.note.sequence",
                "credit-note": "adjustment.consolidate.credit.note.sequence",
                "refund-note": "adjustment.consolidate.credit.note.sequence",
                "out_invoice": "consolidate.invoice.sequence",
                "in_invoice": "consolidate.bill.sequence",
                "debit-note": "adjustment.consolidate.debit.note.sequence",
            }.get(record.x_type)
            if record.x_is_end_of_month_consolidate:
                sequence_code = "end.of.month.consolidate.invoice.sequence"
            if not sequence_code:
                raise ValidationError(_("Invalid invoice type %r") % record.x_type)
            company_prefix = record.company_id.x_consolidate_company_code or ""
            prefix = f"{company_prefix}/" if company_prefix else ""
            name = self.env["ir.sequence"].next_by_code(sequence_code)
            record.name = f"{prefix}{name}"

    def a1_get_access_token(self):
        api_config_id = self.env["api.myinvoice.config"].search(
            [("company_id", "=", self.company_id.id), ("is_active", "=", True)],
            limit=1,
        )

        if not api_config_id:
            api_config_line_id = self.env["api.myinvoice.config.line"].search(
                [("company_id", "=", self.company_id.id)],
                limit=1,
            )
            if not api_config_line_id:
                raise UserError(
                    _(
                        "Your company hasn't configured the LHDN API yet. Please go to Main Menu > E-invoice Module and create a new LHDN API configuration for your company."
                    )
                )
            else:
                api_config_id = api_config_line_id.api_config_id
                api_config_id.action_get_access_token(onbehalfof=self.company_id.id)
        else:
            api_config_id.action_get_access_token()

        return api_config_id.access_token

    def cron_get_consolidate_einvoice_submission_detail(
        self,
    ):
        companies = companies = self.env["res.company"].search([])
        for company in companies:
            api_config_id = self.env["api.myinvoice.config"].search(
                [("company_id", "=", company.id), ("is_active", "=", True)],
                limit=1,
            )

            if not api_config_id:
                continue

            config_recall_times = api_config_id.recall_times
            # Check if recall time is 0 or not. If equal 0 set a fallback value equal 3
            if config_recall_times == 0:
                config_recall_times = 3

            # Search for e-invoices that meet the criteria
            move_over_ids = self.search(
                [
                    ("company_id", "=", company.id),
                    ("x_recall_times", ">=", config_recall_times),
                    ("x_einvoice_state", "in", ["submit", "invalid"]),
                ]
            )
            move_over_ids.write({"x_manual_check": True})
            move_ids_recall = self.search(
                [
                    ("company_id", "=", company.id),
                    ("x_recall_times", "<=", config_recall_times),
                    ("x_einvoice_state", "in", ["submit", "invalid"]),
                ]
            )

            # Process each e-invoice

            for invoice in move_ids_recall:
                invoice.action_get_submission_detail()

            valid_ids = self.search(
                [
                    ("company_id", "=", company.id),
                    ("x_einvoice_state", "in", ["valid"]),
                    ("x_manual_check", "=", False),
                ]
            )

            valid_ids.write({"x_manual_check": True})

    def action_submit(self):
        """
        usage:
            This is main function of e-invoice
            There are 6 types of e-invoice
                invoice, credit note, debit note, self-billed, self-billed credit note, self-bill debit note
            Update info to odoo when have response
            Track info error or success
        """
        for rec in self:
            rec.x_manual_check = False

            invoice_type = rec.x_type
            if invoice_type == "out_invoice":
                type_code = "01"
                is_invoice = True
            elif invoice_type =="in_invoice":
                type_code = "11"
                is_invoice = False
            elif invoice_type in ["credit-note", "bulk-credit-note"] :
                type_code = "02"
                is_invoice = True
            elif invoice_type  =="debit-note":
                type_code = "03"
                is_invoice = True
            elif invoice_type  == "refund-note":
                type_code = "04"
                is_invoice = True
            elif invoice_type =="self-bill-credit-note":
                type_code = "12"
                is_invoice = False
            elif invoice_type =="self-bill-debit-note":
                type_code = "13"
                is_invoice = False
            elif invoice_type =="self-bill-refund-note":
                type_code = "14"
                is_invoice = False
            else:
                raise ValidationError(
                    _("Your invoice has an invalid invoice type code. Please correct it and try submitting again.")
                )


            json_str = json.dumps(
                rec.create_json_data(type_code=type_code, is_invoice=is_invoice),
                separators=(",", ":"),
            )
            base64_str = base64_encode_json(json_str).decode("utf8")

            access_token = self.a1_get_access_token()
            response = rec.post_invoice_api(api_url, base64_str, access_token)
            rec.message_post(body=_("Consoldiate API have sent successful!"))
            child_moves = rec.move_ids
            for child_move in child_moves:
                child_move.message_post(body=_("Consolidate API have sent successful!"))
            if "error" in response:
                err = response["error"]
                details = err.get("details") or []
                messages = [d.get("message") for d in details if d.get("message")]
                error_message = (
                    err.get("message")
                    or (messages and messages[0])
                    or _("Unknown error from MyInvois API")
                )
                raise UserError(_("E-invoice submission failed:\n%s") % error_message)
            elif response["acceptedDocuments"]:
                rec.update(
                    {
                        "x_einvoice_state": "submit",
                        "x_submission_uid": response["acceptedDocuments"][0]["uuid"],
                    }
                )
                for child_move in rec.move_ids:
                    child_move.update({
                        "x_einvoice_state": "submit",
                        "x_submission_uid": response["acceptedDocuments"][0]["uuid"],
                    })
                
                if response["acceptedDocuments"][0]["uuid"]:
                    time.sleep(3)
                    rec.action_get_submission_detail()
            elif response["rejectedDocuments"][0]["error"]["message"]:
                message_detail = response["rejectedDocuments"][0]["error"]["details"][
                    0
                ]["message"]
                if "ArrayItemNotValid" in message_detail:
                    raise UserError(
                        _(
                            "Submission Failed! \nMessage Error: There are some thing wrong with your Product Item. "
                            "\nPlease check carefully these fields (Product classification code, Product Price ...) and try again."
                        )
                    )
                raise UserError(
                    _(
                        "Submission Failed! \nMessage Error: %s "
                        % self.format_key_value(message_detail)
                    )
                )
            return {
                "type": "ir.actions.act_window",
                "name": "Consolidated Invoice",
                "view_mode": "form",
                "res_model": self._name,
                "res_id": rec.id,
                "target": "current",
            }


    def format_key_value(self, data, indent=0):
        indent_space = "-" * indent
        result = []
        if isinstance(data, dict):
            for key, value in data.items():
                if isinstance(value, (dict, list)):
                    result.append(
                        "{indent_space}- {key}:".format(
                            indent_space=indent_space, key=key
                        )
                    )
                    result.append(self.format_key_value(value, indent + 2))
                else:
                    result.append(
                        "{indent_space}- {key}: {value}".format(
                            indent_space=indent_space, key=key, value=value
                        )
                    )
        elif isinstance(data, list):
            for item in data:
                result.append(self.format_key_value(item, indent))
        else:
            result.append(
                "{indent_space}- {data}".format(indent_space=indent_space, data=data)
            )
        return "\n".join(result)

    def generate_tax_payload(self, line, taxable_amount=0):
        result = []
        tax_types = {
            "x_tax_exemtion_amount": ["E", "EXE"],
            "x_sale_tax_amount": ["01", "SST"],
            "x_service_tax_amount": ["02", "SVT"],
            "x_tourism_tax_amount": ["03", "OTH"],
            "x_high_value_goods_tax_amount": ["04", "OTH"],
            "x_low_value_goods_tax_amount": ["05", "OTH"],
            "x_not_applicaple_tax_amount": ["06", "ZRE"],
        }

        if line:
            taxable_amount = line.price_unit
        else:
            taxable_amount = self.consolidate_subtotal
        for tax_type, schemeID in tax_types.items():
            lines_to_process = [line] if line else self.x_consolidate_line_ids

            for current_line in lines_to_process:

                tax_line = self.generate_line_tax_payload(
                    tax_type=tax_type,
                    schemeID=schemeID,
                    taxable_amount=taxable_amount,
                    line=current_line,
                )

                # Add to result if tax line was generated
                if tax_line:
                    result.append(tax_line)
        return result

    def generate_line_tax_payload(self, tax_type, schemeID, taxable_amount, line):
        amount = getattr(line, tax_type, 0.0)
        tax_section = {}
        currency_code = self.currency_id.display_name
        if amount or tax_type == "x_tax_exemtion_amount":
            tax_section.update(
                {
                    "TaxableAmount": [
                        {
                            "_": taxable_amount,
                            "currencyID": currency_code,
                        }
                    ],
                    "TaxAmount": [
                        {
                            "_": amount,
                            "currencyID": currency_code,
                        }
                    ],
                    "TaxCategory": [
                        {
                            "ID": [{"_": schemeID[0]}],
                            "TaxScheme": [
                                {
                                    "ID": [
                                        {
                                            "_": schemeID[1],
                                            "schemeID": "UN/ECE 5153",
                                            "schemeAgencyID": "6",
                                        }
                                    ]
                                }
                            ],
                        }
                    ],
                }
            )
        if (
            tax_type == "x_not_applicaple_tax_amount"
            and tax_type == "x_tax_exemtion_amount"
        ):
            tax_amount = tax_section["TaxAmount"]
            tax_amount[0]["_"] = 0

        if tax_type == "x_tax_exemtion_amount":
            tax_category = tax_section["TaxCategory"]
            tax_category[0]["TaxExemptionReason"] = [
                {"_": self.x_exemption_reason or "NA"}
            ]

        if tax_section and amount != 0 or tax_type == "x_tax_exemtion_amount":
            return tax_section
        return

    def compute_invoice_subtotal_amount(self, include_tax=False):
        invoice_subtotal = sum(line.price_unit for line in self.x_consolidate_line_ids)

        if include_tax:
            invoice_subtotal += sum(
                line.tax_amount for line in self.x_consolidate_line_ids
            )
        return invoice_subtotal

    def create_json_data(self, type_code, is_invoice=True):
        """
        usage: prepare data in order up to MyInvois portal
            there are 3 main parts
            1. General info invoice like total tax, amount, date invoice ...
            2. Line of invoice like products, product classification, price, tax ..
            3. Supplier and buyer's info like TIN, SST, TTx address, name ..
        return:
            data of 3 main parts
        """
        if is_invoice:
            AccountingSupplierParty = self.get_partner_info(
                partner=self.env.company.partner_id, is_invoice=True
            )
            AccountingCustomerParty = self.get_partner_info(
                partner=self.partner_id, is_invoice=True
            )
        else:
            AccountingSupplierParty = self.get_partner_info(partner=self.partner_id)
            AccountingCustomerParty = self.get_partner_info(
                partner=self.env.company.partner_id
            )
        currency_code = self.currency_id.display_name
        data = {
            "_D": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
            "_A": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
            "_B": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
            "Invoice": [
                {
                    "ID": [{"_": self.name}],
                    "IssueDate": [{"_": str(self.x_date)[0:10]}],
                    "IssueTime": [
                        {"_": f"{str(datetime.now()).split(' ')[1].split('.')[0]}Z"}
                    ],
                    "InvoiceTypeCode": [
                        {
                            "_": type_code,
                            "listVersionID": "1.0",
                        }
                    ],
                    "DocumentCurrencyCode": [{"_": currency_code}],
                    "AccountingSupplierParty": AccountingSupplierParty,
                    "AccountingCustomerParty": AccountingCustomerParty,
                    "TaxTotal": [
                        {
                            # Tong tien thue
                            "TaxAmount": [
                                {
                                    "_": self.compute_tax_amount(include_tax=False),
                                    "currencyID": currency_code,
                                }
                            ],
                            "TaxSubtotal": self.generate_tax_payload(
                                taxable_amount=self.consolidate_subtotal, line=False
                            ),
                        }
                    ],
                    "LegalMonetaryTotal": [
                        {
                            "TaxExclusiveAmount": [
                                {
                                    "_": self.compute_invoice_subtotal_amount(
                                        include_tax=False
                                    ),
                                    "currencyID": currency_code,
                                }
                            ],
                            "TaxInclusiveAmount": [
                                {
                                    "_": self.compute_invoice_subtotal_amount(
                                        include_tax=True
                                    ),
                                    "currencyID": currency_code,
                                }
                            ],
                            "PayableAmount": [
                                {
                                    "_": self.compute_invoice_subtotal_amount(
                                        include_tax=True
                                    ),
                                    "currencyID": currency_code,
                                }
                            ],
                        }
                    ],
                }
            ],
        }

        # type 02, 03, 12, 13 is debit note or credit note
        if type_code in ["02", "03", "04", "12", "13", "14"]:
            if self.x_type in ["bulk-credit-note"]:
                data["Invoice"][0]["BillingReference"] = []
                for source_invoice in self.x_source_invoices_for_adjustment:
                    data["Invoice"][0]["BillingReference"].append(                    
                        {
                        "InvoiceDocumentReference": [
                            {
                                "UUID": [
                                    {"_": source_invoice.x_submission_uid or "NA"}
                                ],
                                "ID": [{"_": source_invoice.name or "NA"}],
                            }
                        ]
                    }
                )



            else:
                data["Invoice"][0]["BillingReference"] = [
                    {
                        "InvoiceDocumentReference": [
                            {
                                "UUID": [
                                    {"_": self.x_original_consolidate.x_submission_uid or "NA"}
                                ],
                                "ID": [{"_": self.x_original_consolidate.name or "NA"}],
                            }
                        ]
                    }
                ]

        data["Invoice"][0]["InvoiceLine"] = self.prepare_invoice_line()
        return data

    def compute_tax_amount(self, include_tax=True):
        """
        Compute the total amount for consolidated invoice lines.

        :param include_tax: If True, return total including tax; otherwise, return tax amount only.
        :return: Float amount
        """
        total_tax_amount = sum(line.tax_amount for line in self.x_consolidate_line_ids)
        if not include_tax:
            return total_tax_amount

        total_price_subtotal = sum(
            line.price_subtotal for line in self.x_consolidate_line_ids
        )
        return total_price_subtotal + total_tax_amount

    def get_partner_info(self, partner, is_supplier=True, is_invoice=False):
        """
        usage:
            - get partner's info,
            - is_supplier used to distinguish between supplier or buyer
        params: partner, is_supplier
        return: partner's info
        """

        def get_address(partner):
            return (
                partner.street
                if partner.street
                else (partner.street2 if partner.street2 else "NA")
            )

        country_subentity_code = (
            partner.state_id.einvois_code if partner.state_id.einvois_code else "NA"
        )
        partner_vat = "NA"
        if partner.identification_type == "PASSPORT" and partner.country_id.id != 157:
            partner_vat = "EI00000000020" if is_invoice else "EI00000000030"
        else:
            partner_vat = partner.vat or "NA"

        partner_info = [
            {
                "Party": [
                    {
                        "PartyIdentification": [
                            {"ID": [{"_": partner_vat, "schemeID": "TIN"}]},
                            {
                                "ID": [
                                    {
                                        "_": partner.sst_registration_number or "NA",
                                        "schemeID": "SST",
                                    }
                                ]
                            },
                            {
                                "ID": [
                                    {
                                        "_": partner.ttx_registration_number or "NA",
                                        "schemeID": "TTX",
                                    }
                                ]
                            },
                            {
                                "ID": [
                                    {
                                        "_": partner.identification_number or "NA",
                                        "schemeID": partner.identification_type
                                        or "BRN",
                                    }
                                ]
                            },
                        ],
                        "PostalAddress": [
                            {
                                "CityName": [{"_": partner.state_id.name or "NA"}],
                                # "PostalZone": [{"_": partner.zip or "NA"}],
                                "CountrySubentityCode": [
                                    {
                                        "_": country_subentity_code,
                                    }
                                ],
                                "AddressLine": [
                                    {"Line": [{"_": get_address(partner)}]},
                                ],
                                "Country": [
                                    {
                                        "IdentificationCode": [
                                            {
                                                "_": COUNTRY_CODE_MAP[
                                                    partner.country_id.code
                                                ],
                                                "listID": "ISO3166-1",
                                                "listAgencyID": "6",
                                            }
                                        ]
                                    }
                                ],
                            }
                        ],
                        "PartyLegalEntity": [
                            {"RegistrationName": [{"_": partner.name}]}
                        ],
                        "Contact": [
                            {
                                "Telephone": [{"_": partner.phone}],
                                # Optional
                                "ElectronicMail": [{"_": partner.email}],
                            }
                        ],
                    }
                ],
            }
        ]
        if is_supplier:
            partner_info[0]["Party"][0]["IndustryClassificationCode"] = [
                {
                    "_": partner.a1_einvoice_config_industrial_classification.code
                    or "00000",
                    "name": partner.a1_einvoice_config_industrial_classification.name
                    or "NOT APPLICABLE",
                }
            ]
        return partner_info

    def prepare_invoice_line(self):
        dict_line = []
        currency_code = self.currency_id.display_name
        if self.x_type in ['bulk-credit-note']:
            item_classification_code = '022'
        else:

            item_classification_code = '004'
        for line in self.x_consolidate_line_ids:
            line["tax_amount"]
            item_data = {
                "ID": [{"_": str(line.id)}],
                # Optional
                "InvoicedQuantity": [{"_": float(line.quantity), "unitCode": "C62"}],
                "AllowanceCharge": [
                    {
                        "ChargeIndicator": [{"_": False}],
                        "Amount": [{"_": line.discount, "currencyID": currency_code}],
                    }
                ],
                # Mandatory
                "LineExtensionAmount": [
                    {"_": line.price_subtotal, "currencyID": currency_code}
                ],
                "TaxTotal": [
                    {  # Mandatory
                        "TaxAmount": [
                            {"_": line["tax_amount"], "currencyID": currency_code}
                        ],
                        "TaxSubtotal": self.generate_tax_payload(
                            taxable_amount=line.price_unit, line=line
                        ),
                    }
                ],
                "Item": [
                    {
                        "CommodityClassification": [
                            {  # Mandatory
                                "ItemClassificationCode": [
                                    # Since this is the consolidate invoice then the classification code need to be 004
                                    {"_": item_classification_code, "listID": "CLASS"}
                                ]
                            }
                        ],
                        "Description": [{"_": line.description}],
                    }
                ],
                "Price": [
                    {
                        "PriceAmount": [
                            {"_": line.price_unit, "currencyID": currency_code}
                        ]
                    }
                ],
                "ItemPriceExtension": [
                    {
                        "Amount": [
                            {"_": line.price_subtotal, "currencyID": currency_code}
                        ]
                    }
                ],
            }
            dict_line.append(item_data)

        return dict_line

    def post_invoice_api(self, api_url, base64_str, access_token):
        """
        post info to MyInvoice Portal
        """
        for rec in self:
            url = f"https://{api_url}/api/v1.0/documentsubmissions"
            headers = {
                "Authorization": "Bearer %s" % access_token,
                "Content-Type": "application/json",
            }
            documentHash = document_hash_sha256(base64_str)
            payload = json.dumps(
                {
                    "documents": [
                        {
                            "format": "JSON",
                            "documentHash": documentHash,
                            "codeNumber": self.name,
                            "document": base64_str,
                        }
                    ]
                }
            )
            response = requests.request("POST", url, headers=headers, data=payload)
            self.create_einvoice_log(
                url,
                str(response.status_code) if response and response.status_code else "",
                payload,
                rec.id,
            )
            return response.json()

    def create_einvoice_log(self, name, error_code, json_data, e_invoice_id):
        return None
        # self.env["api.myinvoice.log"].sudo().create(
        #     {
        #         "name": name,
        #         "error_code": error_code,
        #         "data": json_data,
        #         "e_invoice_id": e_invoice_id,
        #     }
        # )

    def action_get_submission_detail(self):
        """
        usage: get detail info of e-invoice when we have uuid
        uuid is id of invoice on MyInvoice Portal
        """
        access_token = self.a1_get_access_token()
        api_base_url = api_url
        url = "https://%s/api/v1.0/documents/%s/details" % (
            api_base_url,
            self.x_submission_uid,
        )

        headers = {"Authorization": "Bearer %s" % access_token}
        payload = {}

        response = requests.request("GET", url, headers=headers, data=payload)
        json_result = response.json()
        self.create_einvoice_log(
            url,
            str(response.status_code) if response and response.status_code else "",
            payload,
            self.id,
        )
        self.x_recall_times += 1
        try:
            if response.status_code == 200:
                if json_result["validationResults"]:
                    if json_result["validationResults"]["status"] == "Invalid":
                        invalid_steps = []
                        for step in json_result["validationResults"]["validationSteps"]:
                            if step["status"] == "Invalid":
                                invalid_steps.append(step)
                        self.message_post(
                            body=_("API Get Submission Details: %s" % invalid_steps)
                        )
                        for child_move in self.move_ids:
                            child_move.message_post(body=_("Consolidate API Get Submission Details: %s" % invalid_steps)
)
                    else:
                        self.message_post(
                            body=_("API Get Submission Details: Document Valid.")
                        )
                        for child_move in self.move_ids:
                            child_move.message_post(body=_(f"Consolidate API Get Submission Details: Document Valid. Consolidate Invoice: {self.name}")
)

                document_status = json_result["status"]
                if document_status:
                    if document_status == "Submitted":
                        self.x_einvoice_state = "submit"
                        self.env["account.move"].browse(self.move_ids.ids).write(
                            {
                                "x_einvoice_state": "submit",
                                "x_submission_ui": json_result["uuid"],
                            }
                        )
                    elif document_status == "Valid":
                        self.write(
                            {
                                "x_validation_time": datetime.strptime(
                                    json_result["dateTimeValidated"],
                                    "%Y-%m-%dT%H:%M:%SZ",
                                ),
                                "x_einvoice_state": "valid",
                                "x_my_einvoice_longid": json_result["longId"],
                                "x_my_einvoice_link_to_portal": f"https://{share_url}/{self.x_submission_uid}/share/{json_result['longId']}",
                            }
                        )
                        self.env["account.move"].browse(self.move_ids.ids).write(
                            {
                                "x_validation_time": datetime.strptime(
                                    json_result["dateTimeValidated"],
                                    "%Y-%m-%dT%H:%M:%SZ",
                                ),
                                "x_submission_uid": json_result["uuid"],
                                "x_einvoice_state": "valid",
                                "x_my_einvoice_longid": json_result["longId"],
                                "x_my_einvoice_link_to_portal": f"https://{share_url}/{self.x_submission_uid}/share/{json_result['longId']}",
                            }
                        )
                    elif document_status == "Invalid":
                        self.x_einvoice_state = "invalid"
                        self.x_my_einvoice_link_to_portal = (
                            f"https://{share_url}/documents/{json_result['uuid']}"
                        )
                        self.env["account.move"].browse(self.move_ids.ids).write(
                            {
                                "x_einvoice_state": "invalid",
                            }
                        )

                    else:
                        self.x_einvoice_state = "cancel"
                        date_str = response.headers.get("Date")
                        validation_time = datetime.strptime(
                            date_str, "%a, %d %b %Y %H:%M:%S GMT"
                        )
                        self.env["account.move"].browse(self.move_ids.ids).write(
                            {
                                "x_validation_time": validation_time,
                                "x_einvoice_state": "cancel",
                            }
                        )
            else:
                self.message_post(
                    body=_(
                        "The e-invoice has been submitted to LHDN. Please wait while our system retrieves the invoice details."
                    )
                )
                for child_move in self.move_ids:
                    child_move.message_post(
                        body=_(
                            "The e-invoice has been submitted to LHDN. Please wait while our system retrieves the invoice details."
                        )
                    )
        except Exception:
            self.message_post(
                body=_(
                    "The e-invoice has been submitted to LHDN. Please wait while our system retrieves the invoice details."
                )
            )
            for child_move in self.move_ids:
                child_move.message_post(
                    body=_(
                        "The e-invoice has been submitted to LHDN. Please wait while our system retrieves the invoice details."
                    )
                )


    def action_cancel(self):
        access_token = self.a1_get_access_token()
        if not access_token:
            raise ValidationError(_("Failed to retrieve access token"))
        url = (
            f"https://{api_url}/api/v1.0/documents/state/{self.x_submission_uid}/state"
        )

        payload = json.dumps({"status": "cancelled", "reason": self.x_cancel_reason})
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }

        try:
            response = requests.put(url, headers=headers, data=payload)
            response.raise_for_status()
            self.x_einvoice_state = "cancel"
            self.action_get_submission_detail()

        except requests.exceptions.RequestException as e:
            error_message = f"Request failed: {str(e)}"
            raise ValidationError(
                _("Error when cancelling invoice: %s" % error_message)
            )
        except Exception as e:
            error_message = str(e)
            raise ValidationError(
                _("Error when cancelling invoice: %s" % error_message)
            )

    def action_open_wizard_cancel_reason(self):
        validation_date = fields.Datetime.from_string(self.x_validation_time)
        time_gap = datetime.now() - validation_date

        if time_gap > timedelta(hours=72):
            raise UserError(
                _(
                    "The E-Invoice cannot be cancel as it was sent more than 72 hours ago."
                )
            )
        action = (
            self.sudo()
            .env.ref("a1_einvoice_to_gov.action_write_cancel_einvoice_reason")
            .read([])[0]
        )
        return action

    def action_open_account_moves(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Journal Entries",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_invoice_tree").id, "list"),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [("id", "in", self.move_ids.ids)],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }
    def action_view_self_bill_credit_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Self Billed's Credit Note Button",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_refund_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("x_type", "=", "refund-note"),
                ("reversed_entry_id", "=", self.id),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    def action_view_refund_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Invoice's Refund Note Button",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_refund_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("reversed_entry_id", "=", self.id),
                ("move_type", "=", "out_refund"),
                ("x_type", "=", "refund-note"),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    def action_view_debit_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Invoice's Debit Note Button",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_debit_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("debit_origin_id", "=", self.id),
                ("move_type", "=", "out_invoice"),
                "|",
                ("x_type", "=", "debit-note"),
                ("x_type", "=", False),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    def action_view_credit_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Invoice's Debit Note ButtonEntries",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_out_credit_note_tree").id, "list"),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("reversed_entry_id", "=", self.id),
                ("move_type", "=", "out_refund"),
                "|",
                ("x_type", "=", "credit-note"),
                ("x_type", "!=", "refund-note"),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    # x_type = fields.Selection(
    #     [
    #         ("self-bill-refund-note", "Self-bill Refund Note"),
    #         ("self-bill-debit-note", "Self-bill Debit Note"),
    #         ("self-bill-credit-note", "Self-bill Credit Note"),
    #         ("credit-note", "Credit Note"),
    #         ("debit-note", "Debit Note"),
    #         ("refund-note", "Refund Note"),
    #     ],
    #     string="Type",
    # )
    def action_view_bill_debit_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Bill's Debit Note Button",
            "res_model": "account.move",
            "view_mode": "tree,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_bill_debit_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("debit_origin_id", "=", self.id),
                ("move_type", "=", "in_invoice"),
                "|",
                ("x_type", "=", "self-bill-debit-note"),
                ("x_type", "=", False),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    def action_view_bill_credit_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Bill's Credit Note Button",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_bill_credit_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("reversed_entry_id", "=", self.id),
                ("move_type", "=", "in_refund"),
                "|",
                ("x_type", "=", "self-bill-credit-note"),
                ("x_type", "!=", "self-bill-refund-note"),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

    def action_view_bill_refund_note(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Bill's Refund Note Button",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (
                    self.env.ref(
                        "a1_einvoice_to_gov.view_account_move_bill_refund_note_list"
                    ).id,
                    "list",
                ),
                (self.env.ref("account.view_move_form").id, "form"),
            ],
            "domain": [
                ("reversed_entry_id", "=", self.id),
                ("move_type", "=", "in_refund"),
                ("x_type", "=", "self-bill-refund-note"),
            ],
            "context": {"default_move_type": "entry"},
            "target": "current",
        }

