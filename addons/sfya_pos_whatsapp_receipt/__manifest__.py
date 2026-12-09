{
    'name': 'SFYA POS WhatsApp Receipt',
    'version': '18.0.1.0.0',
    'summary': 'Share POS receipt images through WhatsApp without an API',
    'category': 'Point of Sale',
    'author': 'SFYA Enterprises',
    'license': 'LGPL-3',
    'depends': ['point_of_sale'],
    'data': [
        'views/pos_config_views.xml',
        'views/res_company_views.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'sfya_pos_whatsapp_receipt/static/src/app/receipt_screen_whatsapp.js',
            'sfya_pos_whatsapp_receipt/static/src/app/receipt_screen_whatsapp.xml',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
