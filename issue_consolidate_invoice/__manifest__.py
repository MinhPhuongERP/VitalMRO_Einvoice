{
    # -*- coding: utf-8 -*-
    "name": "A1 Issue Consolidate Invoice",
    "summary": "A1 Issue Consolidate Invoice",
    "description": """
    """,
    "author": "A1",
    "website": "",
    # Categories can be used to filter modules in modules listing
    # Check https://github.com/odoo/odoo/blob/15.0/odoo/addons/base/data/ir_module_category_data.xml
    # for the full list
    "category": "Accounting",
    "version": "0.1",
    # any module necessary for this one to work correctly
    "depends": ["base", "mail", "account", "a1_einvoice_to_gov"],
    # always loaded
    "data": [
        # "security/ir.model.access.csv",
        # "data/consolidate_bill_sequence.xml",
        # "views/consolidate_invoice.xml",
        # "data/adjustment_consolidate_bill_credit_note_sequence.xml",
        # "data/adjustment_consolidate_bill_debit_note_sequence.xml",
        # "data/adjustment_consolidate_credit_note_sequence.xml",
        # "data/adjustment_consolidate_debit_note_sequence.xml",
        # "data/cron_get_consolidate_invoice_data.xml",
        # "data/cron_end_of_the_month_consolidate_invoice.xml",
        # "data/consolidate_bill_sequence.xml",
        # "data/consolidate_invoice_sequence.xml",
        # "data/end_of_month_consolidate_invoice_sequence.xml",
        # "views/consolidate_bill.xml",
        # "views/consolidate_invoice_buttons.xml",
        # "views/account_move.xml",
        # "views/res_company_view.xml",
    ],
    "installable": True,
    # only loaded in demonstration mode
}
