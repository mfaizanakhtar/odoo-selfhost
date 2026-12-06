from base64 import b64decode
from binascii import Error as Base64Error
from math import isfinite
from uuid import UUID

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError


class PosConfig(models.Model):
    _inherit = 'pos.config'

    sfya_pos_expense_enabled = fields.Boolean(groups='point_of_sale.group_pos_manager')


class PosSession(models.Model):
    _inherit = 'pos.session'

    def sfya_expense_options(self):
        self.ensure_one()
        self.check_access('read')
        user = self.env.user
        if (not user.has_group('point_of_sale.group_pos_user') or self.company_id != self.env.company
                or (self.user_id != user and not user.has_group('point_of_sale.group_pos_manager'))
                or not self.config_id.sudo().sfya_pos_expense_enabled or self.state != 'opened'):
            return False
        products = self.env['product.product'].sudo().search([
            ('can_be_expensed', '=', True), ('company_id', 'in', [False, self.company_id.id]),
        ], order='name')
        journals = self.payment_method_ids.sudo().mapped('journal_id').filtered(
            lambda j: j.company_id == self.company_id and (j == self.cash_journal_id or j.type == 'bank')
        )
        corrections = []
        if user.has_group('point_of_sale.group_pos_manager'):
            corrections = self.env['hr.expense'].sudo().search([
                ('sfya_pilot_session_id', '=', self.id), ('company_id', '=', self.company_id.id),
                ('sfya_pilot_cash_line_ids', '!=', False), ('sheet_id.state', '=', 'submit'),
            ], order='id desc').read(['name', 'total_amount_currency'])
        return {'products': products.read(['display_name']), 'journals': journals.read(['name']),
                'cash_id': self.cash_journal_id.id, 'corrections': corrections}

    def sfya_correct_expense_cash(self, expense_id, expected_amount, amount, reason):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('point_of_sale.group_pos_manager') or self.company_id != self.env.company:
            raise AccessError(_('Only a POS manager can correct this cash expense.'))
        try:
            expected_amount, amount = float(expected_amount), float(amount)
            reason = reason.strip()
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise UserError(_('Enter a valid corrected amount and reason.')) from exc
        if not isfinite(expected_amount) or not isfinite(amount) or not 0 < amount <= 1e9 or not 0 < len(reason) <= 250:
            raise UserError(_('Enter a valid corrected amount and reason.'))
        currency = self.company_id.currency_id
        amount = currency.round(amount)
        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        if self.env.cr.fetchone()[0] != 'opened':
            raise UserError(_('Cash corrections require the original open POS session.'))
        expense = self.env['hr.expense'].sudo().search([
            ('id', '=', expense_id), ('sfya_pilot_session_id', '=', self.id),
            ('company_id', '=', self.company_id.id), ('sfya_pilot_cash_line_ids', '!=', False),
        ], limit=1)
        if not expense or expense.sheet_id.state != 'submit' or amount <= 0:
            raise UserError(_('Only submitted POS cash expenses can be corrected.'))
        previous = expense.total_amount_currency
        if not currency.is_zero(expected_amount - previous):
            raise UserError(_('The expense amount changed. Refresh and retry.'))
        delta = currency.round(previous - amount)
        if not delta:
            return {'amount': previous}
        with self.env.cr.savepoint():
            vals = self._prepare_account_bank_statement_line_vals(
                self, 1 if delta > 0 else -1, abs(delta),
                _('Expense correction (%(user)s): %(reason)s', user=self.env.user.name, reason=reason),
                {'translatedType': _('Cash In') if delta > 0 else _('Cash Out')},
            )
            line = self.env['account.bank.statement.line'].sudo().create(vals)
            expense.write({'total_amount_currency': amount, 'sfya_pilot_cash_line_ids': [(4, line.id)]})
        return {'amount': expense.total_amount_currency}

    def sfya_record_expense(self, payload):
        self.ensure_one()
        self.check_access('read')
        user = self.env.user
        if (not user.has_group('point_of_sale.group_pos_user')
                or self.company_id != self.env.company
                or (self.user_id != user and not user.has_group('point_of_sale.group_pos_manager'))
                or not self.config_id.sudo().sfya_pos_expense_enabled):
            raise AccessError(_('You cannot record expenses in this POS session.'))

        try:
            token = str(UUID(payload['token']))
            amount = float(payload['amount'])
            product_id = int(payload['product_id'])
            journal_id = int(payload['journal_id'])
            description = payload['description'].strip()
            reference = payload.get('bank_reference', '').strip()
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise UserError(_('Invalid expense details.')) from exc
        currency = self.company_id.currency_id
        if not isfinite(amount) or not 0 < amount <= 1e9 or not description or len(description) > 250:
            raise UserError(_('Enter a valid amount and description.'))
        amount = currency.round(amount)
        if amount <= 0 or self.currency_id != currency:
            raise UserError(_('Use a positive amount in the company currency.'))

        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        state = self.env.cr.fetchone()[0]
        expenses = self.env['hr.expense'].sudo().with_company(self.company_id)
        previous = expenses.search([
            ('sfya_pilot_session_id', '=', self.id), ('sfya_pilot_token', '=', token),
        ], limit=1)
        if previous:
            if previous.sfya_pilot_submitter_id != user:
                raise AccessError(_('This submission belongs to another user.'))
            return {'report_id': previous.sheet_id.id}
        if state != 'opened':
            raise UserError(_('Open the POS session before recording an expense.'))

        journal = self.payment_method_ids.sudo().mapped('journal_id').filtered(
            lambda j: j.id == journal_id and j.company_id == self.company_id
        )
        cash = journal and journal == self.cash_journal_id
        if not journal or (not cash and journal.type != 'bank'):
            raise UserError(_('Select a payment source configured on this register.'))
        if cash and payload.get('cash_confirmed') is not True:
            raise UserError(_('Confirm that cash was taken from the till.'))
        if not cash and not 0 < len(reference) <= 120:
            raise UserError(_('Enter the reference for the completed bank payment.'))
        product = self.env['product.product'].sudo().search([
            ('id', '=', product_id), ('can_be_expensed', '=', True),
            ('company_id', 'in', [False, self.company_id.id]),
        ], limit=1)
        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id), ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not product or not employee:
            raise UserError(_('An expense category and an employee linked to your user are required.'))
        method = self.cash_journal_id.sudo().outbound_payment_method_line_ids.filtered(
            lambda line: line.code == 'manual'
        )[:1]
        if not method:
            raise UserError(_('Configure the cash journal manual payment method first.'))

        receipt = payload.get('receipt')
        if receipt:
            try:
                name = receipt['name'].strip()
                data = receipt['data']
                if not 0 < len(name) <= 200 or not 0 < len(data) <= 7_000_000:
                    raise ValueError()
                content = b64decode(data, validate=True)
                if len(content) > 5 * 1024 * 1024 or not content.startswith((b'%PDF-', b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                    raise ValueError()
            except (KeyError, TypeError, AttributeError, ValueError, Base64Error) as exc:
                raise UserError(_('Choose a PDF, JPG or PNG receipt up to 5 MB.')) from exc

        with self.env.cr.savepoint():
            expense = expenses.create({
                'name': description, 'employee_id': employee.id, 'company_id': self.company_id.id,
                'product_id': product.id, 'payment_mode': 'company_account',
                'total_amount_currency': amount, 'currency_id': currency.id,
                'sfya_payment_source_journal_id': journal.id,
                'sfya_pilot_session_id': self.id, 'sfya_pilot_token': token,
                'sfya_pilot_submitter_id': user.id,
                'sfya_pilot_bank_reference': reference if not cash else False,
            })
            if cash:
                vals = self._prepare_account_bank_statement_line_vals(
                    self, -1, amount, _('Expense: %s', description), {'translatedType': _('Cash Out')},
                )
                line = self.env['account.bank.statement.line'].sudo().create(vals)
                expense.write({'pos_cash_session_id': self.id, 'sfya_pilot_cash_line_ids': [(4, line.id)]})
            report = self.env['hr.expense.sheet'].sudo().with_company(self.company_id).create({
                'name': description, 'employee_id': employee.id, 'company_id': self.company_id.id,
                'payment_method_line_id': method.id, 'expense_line_ids': [(6, 0, expense.ids)],
            })
            report.action_submit_sheet()
            if receipt:
                self.env['ir.attachment'].sudo().create({
                    'name': name, 'raw': content, 'res_model': 'hr.expense', 'res_id': expense.id,
                })
        return {'report_id': report.id}

    def action_pos_session_open(self):
        res = super().action_pos_session_open()
        for session in self.filtered(lambda s: s.state == 'opened'):
            session._sfya_sweep_pending_expenses()
        return res

    def _sfya_sweep_pending_expenses(self):
        """Consume any flagged hr.expense rows that haven't been mirrored.

        Picks up both expenses explicitly queued (pos_cash_pending=True)
        and any paid expenses with affects_pos_cash=True that never got
        attached to a session (e.g. paid before this addon was installed
        or while no session was open).
        """
        self.ensure_one()
        pending = self.env['hr.expense'].sudo().search([
            ('state', '=', 'done'),
            ('affects_pos_cash', '=', True),
            ('pos_cash_session_id', '=', False),
        ])
        for exp in pending:
            self.try_cash_in_out(
                'out',
                exp.total_amount_currency,
                'Expense (queued): %s' % (exp.name or ''),
                {'translatedType': 'Cash Out'},
            )
            exp.write({
                'pos_cash_session_id': self.id,
                'pos_cash_pending': False,
            })
