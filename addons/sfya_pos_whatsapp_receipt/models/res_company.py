from odoo import fields, models

DEFAULT_WHATSAPP_RECEIPT_MESSAGE = (
    "Dear {customer}, thank you for shopping at {company}.\n"
    "Invoice {invoice} - PKR {total}\n"
)


class ResCompany(models.Model):
    _inherit = 'res.company'

    sfya_whatsapp_receipt_message = fields.Text(
        string='WhatsApp Receipt Message',
        default=lambda self: DEFAULT_WHATSAPP_RECEIPT_MESSAGE,
        help='Message pre-filled in WhatsApp when the cashier shares a receipt. '
             'Available placeholders: {customer}, {company}, {invoice}, {total}, {date}.',
    )
    sfya_whatsapp_country_code = fields.Char(
        string='WhatsApp Country Code',
        default='92',
        help='Country code prefixed to local phone numbers, for example 92 for Pakistan.',
    )
