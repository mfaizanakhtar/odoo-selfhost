import base64
import logging
import re
import threading

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .receipt_renderer import render_receipt_png
from .res_company import DEFAULT_WHATSAPP_RECEIPT_MESSAGE

_logger = logging.getLogger(__name__)

# A thread-local flag cannot be forged through RPC context, unlike a context
# key.  It is only set while sfya_whatsapp_log() writes its audit fields.
_INTERNAL_WRITE_STATE = threading.local()

MESSAGE_PLACEHOLDER_PATTERN = re.compile(r'\{(customer|company|invoice|total|date)\}')


def _internal_write_allowed():
    return bool(getattr(_INTERNAL_WRITE_STATE, 'active', False))


class PosOrder(models.Model):
    _inherit = 'pos.order'

    sfya_whatsapp_copied_at = fields.Datetime(
        string='WhatsApp Bill Copied At',
        readonly=True,
        copy=False,
    )
    sfya_whatsapp_copied_by_id = fields.Many2one(
        'res.users',
        string='WhatsApp Bill Copied By',
        readonly=True,
        copy=False,
    )
    sfya_whatsapp_last_mode = fields.Selection(
        [('direct', 'Direct chat'), ('group', 'Group')],
        string='WhatsApp Last Mode',
        readonly=True,
        copy=False,
    )
    sfya_whatsapp_last_phone = fields.Char(
        string='WhatsApp Last Phone',
        readonly=True,
        copy=False,
    )

    PROTECTED_WHATSAPP_FIELDS = (
        'sfya_whatsapp_copied_at',
        'sfya_whatsapp_copied_by_id',
        'sfya_whatsapp_last_mode',
        'sfya_whatsapp_last_phone',
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not _internal_write_allowed():
            # POS sync sends every order field, including these ones as empty
            # values. Only reject an attempt to store an actual audit value.
            for vals in vals_list:
                if any(vals.get(field) for field in self.PROTECTED_WHATSAPP_FIELDS):
                    raise AccessError(_(
                        'WhatsApp receipt audit fields can only be set by the '
                        'WhatsApp receipt action.'
                    ))
        return super().create(vals_list)

    def write(self, vals):
        if not _internal_write_allowed():
            for field in self.PROTECTED_WHATSAPP_FIELDS:
                if field not in vals:
                    continue
                # Allow the no-op empty values that POS sync sends, but never
                # let a caller set, change or clear a recorded audit value.
                if vals[field] or any(self.mapped(field)):
                    raise AccessError(_(
                        'WhatsApp receipt audit fields are read-only. Use the '
                        'WhatsApp receipt buttons in the Point of Sale.'
                    ))
        return super().write(vals)

    def _sfya_whatsapp_reference(self):
        self.ensure_one()
        if self.account_move:
            return self.account_move.name
        if self.pos_reference:
            return self.pos_reference
        if self.name and self.name != '/':
            return self.name
        return 'ORDER-%s' % self.id

    def sfya_whatsapp_local_date(self):
        """Return the order date in the company's timezone for receipts."""
        self.ensure_one()
        tz_name = self.company_id.partner_id.tz or 'UTC'
        local_order = self.with_context(tz=tz_name)
        local_dt = fields.Datetime.context_timestamp(local_order, self.date_order)
        return local_dt.strftime('%d %b %Y %I:%M %p')

    def _sfya_whatsapp_check_access(self, operation):
        self.ensure_one()
        # Odoo 18's check_access() covers both ir.model.access rights and the
        # ir.rule record rules (the deprecated check_access_rights pair).
        self.check_access(operation)
        if self.company_id != self.env.company:
            raise AccessError(_(
                'You cannot share an order that belongs to another company.'
            ))
        if not self.config_id.sfya_whatsapp_receipt_enabled:
            raise UserError(_(
                'WhatsApp receipts are not enabled for this Point of Sale.'
            ))
        if self.state in ('draft', 'cancel'):
            raise UserError(_(
                'Only paid or finalized orders can be shared on WhatsApp.'
            ))

    def _sfya_whatsapp_normalize_phone(self, phone):
        """Normalize a customer phone number to wa.me digits."""
        self.ensure_one()
        digits = re.sub(r'\D', '', phone or '')
        if digits.startswith('00'):
            digits = digits[2:]

        country_code = re.sub(
            r'\D', '', self.company_id.sfya_whatsapp_country_code or ''
        ) or '92'
        if digits.startswith('0'):
            digits = country_code + digits[1:]
        elif len(digits) == 10 and digits.startswith('3'):
            digits = country_code + digits

        if not 10 <= len(digits) <= 15:
            raise UserError(_(
                'The customer phone number "%(phone)s" is not valid. Enter a '
                'number with 10 to 15 digits, including the country code.',
                phone=phone or '',
            ))
        return digits

    def _sfya_whatsapp_message(self, reference):
        self.ensure_one()
        company = self.company_id
        partner = self.partner_id
        template = company.sfya_whatsapp_receipt_message or DEFAULT_WHATSAPP_RECEIPT_MESSAGE
        values = {
            'customer': partner.name or _('Customer'),
            'company': company.name or '',
            'invoice': reference,
            'total': '{:,.2f}'.format(self.amount_total or 0.0),
            'date': self.sfya_whatsapp_local_date(),
        }

        def replace(match):
            return str(values.get(match.group(1), match.group(0)))

        return MESSAGE_PLACEHOLDER_PATTERN.sub(replace, template).rstrip()

    def sfya_whatsapp_payload(self):
        """Return the phone, message and PNG image for this order's receipt."""
        self.ensure_one()
        self._sfya_whatsapp_check_access('read')

        partner = self.partner_id
        raw_phone = self.mobile
        if not raw_phone and partner:
            raw_phone = partner.mobile or partner.phone
        if not raw_phone:
            raise UserError(_(
                'This order has no customer phone number. Add a mobile number '
                'to the customer before sharing the receipt.'
            ))

        phone = self._sfya_whatsapp_normalize_phone(raw_phone)
        reference = self._sfya_whatsapp_reference()
        image = render_receipt_png(self, reference)
        safe_reference = re.sub(r'[^A-Za-z0-9_-]+', '-', reference).strip('-') or str(self.id)

        return {
            'phone': phone,
            'text': self._sfya_whatsapp_message(reference),
            'image_b64': base64.b64encode(image).decode('ascii'),
            'filename': 'receipt-%s.png' % safe_reference,
        }

    def sfya_whatsapp_log(self, mode, phone):
        """Record that the receipt image was copied to the clipboard."""
        self.ensure_one()
        self._sfya_whatsapp_check_access('write')
        if mode not in ('direct', 'group'):
            raise UserError(_('Invalid WhatsApp receipt mode: %s', mode))

        _INTERNAL_WRITE_STATE.active = True
        try:
            self.write({
                'sfya_whatsapp_copied_at': fields.Datetime.now(),
                'sfya_whatsapp_copied_by_id': self.env.uid,
                'sfya_whatsapp_last_mode': mode,
                'sfya_whatsapp_last_phone': phone or False,
            })
        finally:
            _INTERNAL_WRITE_STATE.active = False
        _logger.info(
            'POS WhatsApp receipt copied for order %s (mode=%s, user=%s)',
            self.id, mode, self.env.user.login,
        )
        return True
