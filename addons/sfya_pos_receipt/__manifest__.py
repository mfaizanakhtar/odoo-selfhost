{
    'name': 'SFYA POS Receipt',
    'version': '18.0.3.0.0',
    'summary': 'SFYA-branded receipt layouts for Point of Sale',
    'category': 'Point of Sale',
    'author': 'SFYA Enterprises',
    'license': 'LGPL-3',
    'depends': ['point_of_sale', 'account'],
    'data': [
        'views/pos_config_views.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'sfya_pos_receipt/static/src/app/order_receipt_patch.js',
            'sfya_pos_receipt/static/src/app/order_receipt.xml',
            'sfya_pos_receipt/static/src/app/receipt_screen_patch.js',
            'sfya_pos_receipt/static/src/scss/receipt.scss',
            'sfya_pos_receipt/static/src/app/ticket_screen_patch.js',
            'sfya_pos_receipt/static/src/app/ticket_screen.xml',
            'sfya_pos_receipt/static/src/app/discount_popup.js',
            'sfya_pos_receipt/static/src/app/discount_popup.xml',
            'sfya_pos_receipt/static/src/app/discount_button.js',
            'sfya_pos_receipt/static/src/app/discount_button.xml',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
