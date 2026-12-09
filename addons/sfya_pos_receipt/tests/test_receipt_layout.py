from odoo.tests import tagged, TransactionCase


@tagged('post_install', '-at_install', 'sfya_pos_receipt')
class TestReceiptLayout(TransactionCase):
    """The receipt layout is a plain pos.config selection: it must exist with
    the formal4 default and accept every layout the frontend knows about."""

    LAYOUTS = ('classic', 'formal1', 'formal3', 'formal4')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.env['pos.config'].create({'name': 'SFYA Receipt Layout'})

    def test_field_definition(self):
        field = self.env['pos.config']._fields['sfya_receipt_layout']
        self.assertEqual(field.type, 'selection')
        self.assertTrue(field.required)
        default = (
            field.default(self.env['pos.config'])
            if callable(field.default)
            else field.default
        )
        self.assertEqual(default, 'formal4')
        self.assertEqual(
            [value for value, _label in field.selection],
            list(self.LAYOUTS),
        )

    def test_default_layout(self):
        self.assertEqual(self.config.sfya_receipt_layout, 'formal4')

    def test_every_layout_can_be_written(self):
        for layout in self.LAYOUTS:
            self.config.write({'sfya_receipt_layout': layout})
            self.assertEqual(self.config.sfya_receipt_layout, layout)

    def test_unknown_layout_is_rejected(self):
        with self.assertRaises(Exception):
            self.config.write({'sfya_receipt_layout': 'nope'})

    def test_layout_is_sent_to_cashiers(self):
        """The field is manager-only, but the register (cashier) must still
        receive the selected layout so printing follows the setting."""
        cashier = self.env['res.users'].create({
            'name': 'Receipt Layout Cashier',
            'login': 'receipt_layout_cashier',
            'groups_id': [
                (6, 0, [self.env.ref('point_of_sale.group_pos_user').id])
            ],
        })
        self.config.write({'sfya_receipt_layout': 'formal3'})
        self.env.flush_all()
        result = self.env['pos.config'].with_user(cashier)._load_pos_data({
            'pos.session': {'data': [{'config_id': self.config.id}]},
        })
        row = next(row for row in result['data'] if row['id'] == self.config.id)
        self.assertEqual(row['sfya_receipt_layout'], 'formal3')
