import base64
import io

from PIL import Image

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon


@tagged('post_install', '-at_install', 'sfya_whatsapp_receipt')
class TestWhatsAppReceipt(TestPointOfSaleCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.pos_config.sfya_whatsapp_receipt_enabled = True
        cls.pos_config.open_ui()
        cls.session = cls.pos_config.current_session_id
        cls.session.state = 'opened'
        cls.customer = cls.env['res.partner'].create({
            'name': 'WhatsApp Customer',
            'mobile': '03001234567',
        })

    def _create_order(self, partner=None, state='paid'):
        partner = partner or self.customer
        return self.env['pos.order'].create({
            'session_id': self.session.id,
            'partner_id': partner.id,
            'state': state,
            'pos_reference': 'WHATSAPP-TEST-1',
            'amount_total': 155.0,
            'amount_tax': 15.0,
            'amount_paid': 200.0,
            'amount_return': 45.0,
            'lines': [
                (0, 0, {
                    'name': 'Line 1',
                    'product_id': self.product3.id,
                    'full_product_name': (
                        'Extra long imported product name with several descriptive '
                        'words for wrapping test'
                    ),
                    'qty': 2,
                    'price_unit': 50.0,
                    'discount': 10.0,
                    'price_subtotal': 90.0,
                    'price_subtotal_incl': 99.0,
                }),
                (0, 0, {
                    'name': 'Line 2',
                    'product_id': self.product4.id,
                    'full_product_name': 'Second product',
                    'qty': 1,
                    'price_unit': 50.0,
                    'discount': 0.0,
                    'price_subtotal': 50.0,
                    'price_subtotal_incl': 56.0,
                }),
            ],
            'payment_ids': [
                (0, 0, {
                    'payment_method_id': self.cash_payment_method.id,
                    'amount': 200.0,
                }),
            ],
        })

    def test_company_defaults(self):
        self.assertEqual(self.company.sfya_whatsapp_country_code, '92')
        self.assertIn('{customer}', self.company.sfya_whatsapp_receipt_message)

    def test_switch_is_exposed_to_pos_frontend(self):
        data = self.pos_config._load_pos_data({
            'pos.session': {'data': [{'config_id': self.pos_config.id}]},
        })
        self.assertIn('sfya_whatsapp_receipt_enabled', data['data'][0])
        self.assertTrue(data['data'][0]['sfya_whatsapp_receipt_enabled'])

    def test_phone_normalization(self):
        order = self._create_order()
        cases = {
            '03001234567': '923001234567',
            '3001234567': '923001234567',
            '923001234567': '923001234567',
            '00923001234567': '923001234567',
            '+92 300 1234567': '923001234567',
            '0345-123-4567': '923451234567',
        }
        for raw, expected in cases.items():
            self.assertEqual(
                order._sfya_whatsapp_normalize_phone(raw),
                expected,
                'Unexpected normalization for %s' % raw,
            )

        for invalid in ('12345', '', 'not-a-phone', '0000000000'):
            with self.assertRaises(UserError, msg='Expected failure for %r' % invalid):
                order._sfya_whatsapp_normalize_phone(invalid)

    def test_payload_text_substitution_is_literal(self):
        partner = self.env['res.partner'].create({
            'name': 'Ayesha {company} {total}',
            'mobile': '03001234567',
        })
        order = self._create_order(partner)
        payload = order.sfya_whatsapp_payload()

        self.assertIn('Ayesha {company} {total}', payload['text'])
        self.assertIn(self.company.name, payload['text'])
        self.assertIn('WHATSAPP-TEST-1', payload['text'])
        self.assertIn('155.00', payload['text'])
        self.assertNotIn('{invoice}', payload['text'])
        self.assertNotIn('{date}', payload['text'])
        self.assertEqual(payload['phone'], '923001234567')
        self.assertEqual(payload['filename'], 'receipt-WHATSAPP-TEST-1.png')

    def test_payload_renders_png_with_lines(self):
        order = self._create_order()
        payload = order.sfya_whatsapp_payload()
        image_bytes = base64.b64decode(payload['image_b64'])

        self.assertTrue(image_bytes.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertGreater(len(image_bytes), 5000)
        with Image.open(io.BytesIO(image_bytes)) as image:
            self.assertEqual(image.format, 'PNG')
            self.assertGreaterEqual(image.width, 700)
            self.assertGreater(image.height, 400)

    def test_payload_requires_phone(self):
        partner = self.env['res.partner'].create({'name': 'No Phone Customer'})
        order = self._create_order(partner)
        with self.assertRaisesRegex(UserError, 'no customer phone number'):
            order.sfya_whatsapp_payload()

    def test_disabled_register_raises(self):
        order = self._create_order()
        self.pos_config.sfya_whatsapp_receipt_enabled = False
        with self.assertRaisesRegex(UserError, 'not enabled'):
            order.sfya_whatsapp_payload()

    def test_unfinalized_order_raises(self):
        order = self._create_order(state='draft')
        with self.assertRaisesRegex(UserError, 'Only paid or finalized'):
            order.sfya_whatsapp_payload()

    def test_cross_company_raises(self):
        order = self._create_order()
        other_company = self.company_data_2['company']
        with self.assertRaises(AccessError):
            order.with_company(other_company).sfya_whatsapp_payload()

    def test_pos_user_can_use_buttons_and_other_users_cannot(self):
        order = self._create_order()
        pos_user = self.env['res.users'].create({
            'name': 'WhatsApp POS Cashier',
            'login': 'whatsapp_pos_cashier',
            'company_id': self.company.id,
            'company_ids': [(6, 0, [self.company.id])],
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('point_of_sale.group_pos_user').id,
            ])],
        })
        payload = order.with_user(pos_user).sfya_whatsapp_payload()
        self.assertEqual(payload['phone'], '923001234567')
        self.assertTrue(
            order.with_user(pos_user).sfya_whatsapp_log('direct', payload['phone'])
        )
        self.assertEqual(order.sfya_whatsapp_last_mode, 'direct')

        plain_user = self.env['res.users'].create({
            'name': 'No POS Access',
            'login': 'whatsapp_no_pos',
            'company_id': self.company.id,
            'company_ids': [(6, 0, [self.company.id])],
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        with self.assertRaises(AccessError):
            order.with_user(plain_user).sfya_whatsapp_payload()

    def test_log_writes_audit_fields(self):
        order = self._create_order()
        before = fields.Datetime.now()

        self.assertTrue(order.sfya_whatsapp_log('direct', '923001234567'))
        self.assertEqual(order.sfya_whatsapp_last_mode, 'direct')
        self.assertEqual(order.sfya_whatsapp_last_phone, '923001234567')
        self.assertEqual(order.sfya_whatsapp_copied_by_id, self.env.user)
        self.assertGreaterEqual(order.sfya_whatsapp_copied_at, before)

        self.assertTrue(order.sfya_whatsapp_log('group', '923001234567'))
        self.assertEqual(order.sfya_whatsapp_last_mode, 'group')
        self.assertEqual(order.sfya_whatsapp_last_phone, '923001234567')

        with self.assertRaisesRegex(UserError, 'Invalid WhatsApp receipt mode'):
            order.sfya_whatsapp_log('email', '923001234567')

    def test_audit_fields_cannot_be_written_directly(self):
        order = self._create_order()
        with self.assertRaises(AccessError):
            order.write({'sfya_whatsapp_last_mode': 'direct'})
        with self.assertRaises(AccessError):
            order.with_context(sfya_whatsapp_internal_write=True).write({
                'sfya_whatsapp_last_mode': 'direct',
            })
        with self.assertRaises(AccessError):
            self.env['pos.order'].create({
                'session_id': self.session.id,
                'partner_id': self.customer.id,
                'state': 'paid',
                'amount_total': 0.0,
                'amount_tax': 0.0,
                'amount_paid': 0.0,
                'sfya_whatsapp_last_mode': 'direct',
            })

    def test_pos_sync_empty_audit_values_are_allowed(self):
        """POS sync sends every order field, including these ones as empty."""
        order = self.env['pos.order'].create({
            'session_id': self.session.id,
            'partner_id': self.customer.id,
            'state': 'paid',
            'amount_total': 10.0,
            'amount_tax': 0.0,
            'amount_paid': 10.0,
            'amount_return': 0.0,
            'sfya_whatsapp_copied_at': False,
            'sfya_whatsapp_copied_by_id': False,
            'sfya_whatsapp_last_mode': False,
            'sfya_whatsapp_last_phone': False,
        })
        order.write({
            'sfya_whatsapp_copied_at': False,
            'sfya_whatsapp_last_mode': False,
            'sfya_whatsapp_last_phone': '',
        })
        order.sfya_whatsapp_log('direct', '923001234567')
        # A recorded audit value can never be cleared afterwards.
        with self.assertRaises(AccessError):
            order.write({'sfya_whatsapp_last_mode': False})
        with self.assertRaises(AccessError):
            order.write({'sfya_whatsapp_last_phone': ''})
