from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class ResPartner(models.Model):
    _inherit = 'res.partner'
    sfya_hide_pos_balances = fields.Boolean(
        string='Hide from POS Outstanding Balances',
        groups='point_of_sale.group_pos_manager',
        copy=False,
        help='Hide this customer from POS Outstanding Balances only. Accounting and checkout are unchanged.',
    )
    is_shareholder = fields.Boolean(
        string='Shareholder / Partner',
        default=False,
        help='If checked, this partner appears in the POS Partner Drawing flow.',
    )

    @api.model
    def _load_pos_data_fields(self, config_id):
        fields = super()._load_pos_data_fields(config_id)
        fields += ['supplier_rank', 'is_shareholder']
        return fields

    @api.model
    def get_customer_overview_tags(self):
        """Return the existing Contact Tags available in this POS context."""
        return [
            {'id': tag.id, 'name': tag.name}
            for tag in self.env['res.partner.category'].search([], order='name, id')
        ]

    @api.model
    def _validate_customer_overview_tag(self, tag_id):
        """Resolve an optional tag without silently widening invalid filters."""
        if tag_id is None or tag_id is False or tag_id == '':
            return None
        if type(tag_id) is not int or tag_id <= 0:
            raise UserError(_('Invalid customer tag. Please select an existing Contact Tag.'))
        tag = self.env['res.partner.category'].search([('id', '=', tag_id)], limit=1)
        if not tag:
            raise UserError(_('Customer tag is no longer available. Please select another Contact Tag.'))
        return tag.id

    @api.model
    def get_customer_balances(self, tag_id=None):
        """Return partners with non-zero net balance (AR - AP) for POS overview."""
        if not self.env.user.has_group('point_of_sale.group_pos_user'):
            raise AccessError(_('Point of Sale access is required.'))
        tag_id = self._validate_customer_overview_tag(tag_id)
        self.flush_model(['sfya_hide_pos_balances'])
        self.env.cr.execute("""
            SELECT
                aml.partner_id,
                rp.name,
                SUM(aml.debit) - SUM(aml.credit) AS balance
            FROM account_move_line aml
            JOIN account_move am ON am.id = aml.move_id
            JOIN account_account aa ON aa.id = aml.account_id
            JOIN res_partner rp ON rp.id = aml.partner_id
            WHERE aa.account_type IN ('asset_receivable', 'liability_payable')
              AND am.state = 'posted'
              AND aml.partner_id IS NOT NULL
              AND aml.company_id = %s
              AND rp.sfya_hide_pos_balances IS NOT TRUE
            GROUP BY aml.partner_id, rp.name
            HAVING ABS(SUM(aml.debit) - SUM(aml.credit)) > 0.005
            ORDER BY balance DESC
        """, (self.env.company.id,))
        rows = self.env.cr.fetchall()
        if tag_id is not None:
            # Keep archived balance partners and the existing SQL visibility.
            matching_partner_ids = set(self.sudo().with_context(active_test=False).search([
                ('id', 'in', [row[0] for row in rows]),
                '|',
                ('category_id', 'in', [tag_id]),
                ('commercial_partner_id.category_id', 'in', [tag_id]),
            ]).ids)
            rows = [row for row in rows if row[0] in matching_partner_ids]
        partner_ids = [row[0] for row in rows]
        common = [('company_id', '=', self.env.company.id), ('partner_id', 'in', partner_ids)]
        payments = self.env['account.payment'].sudo().search(common + [
            ('payment_type', '=', 'inbound'), ('partner_type', '=', 'customer'),
            ('state', 'in', ['in_process', 'paid']), ('move_id.state', '=', 'posted'),
            ('sfya_salary_kind', '=', False),
            ('destination_account_id.account_type', '=', 'asset_receivable'),
        ], order='date desc, id desc')
        bills = self.env['account.move'].sudo().search(common + [
            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
            ('invoice_date', '!=', False),
        ], order='invoice_date desc, id desc')
        last_payments, last_bills = {}, {}
        today = fields.Date.context_today(self.with_context(tz='Asia/Karachi'))
        today_collections = {}
        for payment in payments:
            last_payments.setdefault(payment.partner_id.id, payment)
            if payment.date == today:
                totals = today_collections.setdefault(payment.partner_id.id, {})
                key = (payment.journal_id.id, payment.currency_id.id)
                collection = totals.setdefault(key, {
                    'amount': 0, 'currency': payment.currency_id.name,
                    'mode': payment.journal_id.name,
                })
                collection['amount'] += payment.amount
        for bill in bills:
            last_bills.setdefault(bill.partner_id.id, bill)
        result = []
        can_statement = self._can_open_customer_overview_statement()
        for partner_id, name, balance in rows:
            payment = last_payments.get(partner_id)
            bill = last_bills.get(partner_id)
            result.append({
                'partner_id': partner_id, 'partner_name': name, 'balance': round(balance, 2),
                'can_statement': can_statement,
                'today_collections': list(today_collections.get(partner_id, {}).values()),
                'last_payment': payment and {
                    'date': fields.Date.to_string(payment.date), 'amount': payment.amount,
                    'currency': payment.currency_id.name, 'mode': payment.journal_id.name,
                },
                'last_bill': bill and {
                    'date': fields.Date.to_string(bill.invoice_date), 'amount': bill.amount_total,
                    'currency': bill.currency_id.name,
                },
            })
        return result

    @api.model
    def _can_open_customer_overview_statement(self):
        return bool(self.env.ref(
            'sfya_customer_statement.action_report_customer_statement', raise_if_not_found=False,
        )) and self.env['sfya.statement.wizard'].has_access('create')

    @api.model
    def open_customer_overview_statement(self, partner_id):
        if not self._can_open_customer_overview_statement():
            raise UserError(_('Customer statements are not available to your user.'))
        if type(partner_id) is not int:
            raise UserError(_('Invalid customer.'))
        partner = self.search([('id', '=', partner_id)])
        if not partner:
            raise UserError(_('Customer not found.'))
        wizard = self.env['sfya.statement.wizard'].create({'partner_id': partner.id})
        report = self.env.ref('sfya_customer_statement.action_report_customer_statement')
        return f'/report/pdf/{report.report_name}/{wizard.id}'
