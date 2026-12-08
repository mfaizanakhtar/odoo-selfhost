{
    'name': 'SFYA POS Expense Bridge',
    'version': '18.0.3.0.0',
    'summary': 'Mirror paid hr.expense as POS cash-out on the open session',
    'category': 'Point of Sale',
    'author': 'SFYA Enterprises',
    'license': 'LGPL-3',
    'depends': ['point_of_sale', 'hr', 'hr_expense'],
    'data': [
        'security/ir.model.access.csv',
        'security/sfya_pos_expense_draft_security.xml',
        'views/hr_expense_views.xml',
    ],
    'assets': {'point_of_sale._assets_pos': ['sfya_pos_expense_bridge/static/src/app/*']},
    'installable': True,
    'application': False,
    'auto_install': False,
}
