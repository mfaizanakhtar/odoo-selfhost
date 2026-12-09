from odoo import fields, models


class PosConfig(models.Model):
    _inherit = 'pos.config'

    sfya_whatsapp_receipt_enabled = fields.Boolean(
        string='WhatsApp Receipt',
        default=False,
        help='Show the WhatsApp receipt buttons on the payment receipt screen '
             'for this Point of Sale. The buttons are only shown when the order '
             'has a customer with a phone number.',
    )
