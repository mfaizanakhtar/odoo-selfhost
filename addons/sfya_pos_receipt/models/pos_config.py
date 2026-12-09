from odoo import api, fields, models

SFYA_RECEIPT_LAYOUT_SELECTION = [
    ('classic', 'Classic (SFYA receipt)'),
    ('formal1', 'Formal 1 (Structured grid)'),
    ('formal3', 'Formal 3 (Statement)'),
    ('formal4', 'Formal 4 (Ledger split)'),
]

SFYA_DEFAULT_RECEIPT_LAYOUT = 'formal4'


class PosConfig(models.Model):
    _inherit = 'pos.config'

    sfya_receipt_layout = fields.Selection(
        selection=SFYA_RECEIPT_LAYOUT_SELECTION,
        string='Receipt Layout',
        default=SFYA_DEFAULT_RECEIPT_LAYOUT,
        required=True,
        groups='point_of_sale.group_pos_manager',
        help='Layout printed by this Point of Sale. Reload the POS '
             '(or restart the session) after changing it so the register '
             'picks up the new value. Reprints always use the layout that '
             'is selected at print time.',
    )

    @api.model
    def _load_pos_data(self, data):
        result = super()._load_pos_data(data)
        # `sfya_receipt_layout` is restricted to POS managers, but every
        # cashier has to print the layout the manager selected. Read only that
        # value with sudo and add it to the config records sent to the register
        # (adding the value is not a schema change; the field itself stays
        # manager-only in the backend).
        records = result.get('data') or []
        if records:
            values = {
                config['id']: config['sfya_receipt_layout']
                for config in self.sudo().search_read(
                    [('id', 'in', [record['id'] for record in records])],
                    ['id', 'sfya_receipt_layout'],
                )
            }
            for record in records:
                record['sfya_receipt_layout'] = (
                    values.get(record['id']) or SFYA_DEFAULT_RECEIPT_LAYOUT
                )
        return result
