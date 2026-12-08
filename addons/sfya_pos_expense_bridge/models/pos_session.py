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
        reversals = []
        if user.has_group('point_of_sale.group_pos_manager'):
            linked_cash = [
                ('sfya_pilot_session_id', '=', self.id), ('company_id', '=', self.company_id.id),
                ('sfya_pilot_cash_line_ids', '!=', False), ('sfya_pilot_reversal_line_ids', '=', False),
            ]
            corrections = self.env['hr.expense'].sudo().search(
                linked_cash + [('sheet_id.state', '=', 'submit')], order='id desc',
            ).read(['name', 'total_amount_currency'])
            reversals = self.env['hr.expense'].sudo().search(
                linked_cash + [('sheet_id.state', 'in', ('submit', 'approve', 'cancel'))], order='id desc',
            ).read(['name', 'total_amount_currency'])
        return {'products': products.read(['display_name']), 'journals': journals.read(['name']),
                'cash_id': self.cash_journal_id.id, 'corrections': corrections,
                'reversals': reversals}

    def _sfya_expense_draft_access(self):
        """Shared authorization for the bulk draft workflow.

        Mirrors ``sfya_expense_options`` / ``sfya_record_expense``: the user
        must be a POS user of this company, must own the session (or be a POS
        manager) and the register switch must be on. It also requires the
        session to still be open, because drafts are only editable then.
        """
        self.ensure_one()
        self.check_access('read')
        user = self.env.user
        if (not user.has_group('point_of_sale.group_pos_user')
                or self.company_id != self.env.company
                or (self.user_id != user and not user.has_group('point_of_sale.group_pos_manager'))
                or not self.config_id.sudo().sfya_pos_expense_enabled):
            raise AccessError(_('You cannot record expenses in this POS session.'))
        if self.state != 'opened':
            raise UserError(_('Open the POS session before recording an expense.'))

    def _sfya_expense_draft_product(self, product_id):
        product = self.env['product.product'].sudo().search([
            ('id', '=', product_id), ('can_be_expensed', '=', True),
            ('company_id', 'in', [False, self.company_id.id]),
        ], limit=1)
        if not product:
            raise UserError(_('Select an expense category that can be expensed in this company.'))
        return product

    def _sfya_expense_draft_journal(self, journal_id):
        journal = self.payment_method_ids.sudo().mapped('journal_id').filtered(
            lambda j: j.id == journal_id and j.company_id == self.company_id
            and (j == self.cash_journal_id or j.type == 'bank')
        )[:1]
        if not journal:
            raise UserError(_('Select a payment source configured on this register.'))
        return journal

    def _sfya_expense_draft_receipt(self, receipt):
        """Validate a receipt payload and return (name, content)."""
        try:
            name = receipt['name'].strip()
            data = receipt['data']
            if not 0 < len(name) <= 200 or not 0 < len(data) <= 7_000_000:
                raise ValueError()
            content = b64decode(data, validate=True)
            if len(content) > 5 * 1024 * 1024 or not content.startswith(
                    (b'%PDF-', b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                raise ValueError()
        except (KeyError, TypeError, AttributeError, ValueError, Base64Error) as exc:
            raise UserError(_('Choose a PDF, JPG or PNG receipt up to 5 MB.')) from exc
        return name, content

    def _sfya_expense_draft_employee(self):
        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.env.user.id), ('company_id', '=', self.company_id.id),
        ], limit=1)
        if not employee:
            raise UserError(_('An employee linked to your user is required to post expenses.'))
        return employee

    def _sfya_expense_draft_cash_method(self):
        method = self.cash_journal_id.sudo().outbound_payment_method_line_ids.filtered(
            lambda line: line.code == 'manual'
        )[:1]
        if not method:
            raise UserError(_('Configure the cash journal manual payment method first.'))
        return method

    def _sfya_expense_totals(self, drafts):
        cash_total = 0.0
        totals = {}
        for draft in drafts:
            journal_id = draft.journal_id.id
            totals[journal_id] = totals.get(journal_id, 0.0) + draft.amount
            if draft.journal_id == self.cash_journal_id:
                cash_total += draft.amount
        return totals, cash_total

    def sfya_expense_draft_list(self):
        self._sfya_expense_draft_access()
        drafts = self.env['sfya.pos.expense.draft'].sudo().search([
            ('session_id', '=', self.id), ('state', '=', 'draft'),
        ], order='id')
        products = self.env['product.product'].sudo().search([
            ('can_be_expensed', '=', True), ('company_id', 'in', [False, self.company_id.id]),
        ], order='name')
        journals = self.payment_method_ids.sudo().mapped('journal_id').filtered(
            lambda j: j.company_id == self.company_id and (j == self.cash_journal_id or j.type == 'bank')
        )
        totals, cash_total = self._sfya_expense_totals(drafts)
        return {
            'products': products.read(['display_name']),
            'journals': journals.read(['name']),
            'cash_id': self.cash_journal_id.id,
            'drafts': [{
                'id': draft.id,
                'product_id': draft.product_id.id,
                'description': draft.description,
                'amount': draft.amount,
                'journal_id': draft.journal_id.id,
                'has_receipt': bool(draft.attachment_id),
                'bank_reference': draft.bank_reference or '',
            } for draft in drafts],
            'totals': totals,
            'cash_total': cash_total,
        }

    def sfya_expense_save(self, payload):
        self._sfya_expense_draft_access()
        if not isinstance(payload, dict):
            raise UserError(_('Invalid expense details.'))
        try:
            draft_id = int(payload['id']) if payload.get('id') else False
            product_id = int(payload['product_id'])
            journal_id = int(payload['journal_id'])
            amount = float(payload['amount'])
            description = str(payload['description']).strip()
            reference = str(payload.get('bank_reference') or '').strip()
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise UserError(_('Invalid expense details.')) from exc
        if (not isfinite(amount) or not 0 < amount <= 1e9 or not description
                or len(description) > 250 or len(reference) > 120):
            raise UserError(_('Enter a valid amount, category, payment source and description.'))

        currency = self.company_id.currency_id
        amount = currency.round(amount)
        if amount <= 0:
            raise UserError(_('Use a positive amount in the company currency.'))
        product = self._sfya_expense_draft_product(product_id)
        journal = self._sfya_expense_draft_journal(journal_id)
        receipt = payload.get('receipt')
        receipt_data = self._sfya_expense_draft_receipt(receipt) if receipt else None

        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        if self.env.cr.fetchone()[0] != 'opened':
            raise UserError(_('Open the POS session before recording an expense.'))

        Draft = self.env['sfya.pos.expense.draft'].sudo().with_company(self.company_id)
        with self.env.cr.savepoint():
            vals = {
                'product_id': product.id,
                'description': description,
                'amount': amount,
                'journal_id': journal.id,
                'bank_reference': reference if journal != self.cash_journal_id else False,
            }
            if draft_id:
                draft = Draft.search([
                    ('id', '=', draft_id), ('session_id', '=', self.id), ('state', '=', 'draft'),
                ], limit=1)
                if not draft:
                    raise UserError(_('This expense draft is no longer available. Refresh and retry.'))
                draft.write(vals)
            else:
                draft = Draft.create({
                    **vals,
                    'session_id': self.id,
                    'company_id': self.company_id.id,
                    'currency_id': currency.id,
                    'created_by_id': self.env.user.id,
                })
            if receipt_data:
                name, content = receipt_data
                if draft.attachment_id:
                    draft.attachment_id.write({'name': name, 'raw': content})
                else:
                    attachment = self.env['ir.attachment'].sudo().create({
                        'name': name, 'raw': content,
                        'res_model': 'sfya.pos.expense.draft', 'res_id': draft.id,
                    })
                    draft.write({'attachment_id': attachment.id})
        count = Draft.search_count([('session_id', '=', self.id), ('state', '=', 'draft')])
        return {'id': draft.id, 'has_receipt': bool(draft.attachment_id), 'count': count}

    def sfya_expense_draft_delete(self, draft_id):
        self._sfya_expense_draft_access()
        try:
            draft_id = int(draft_id)
        except (ValueError, TypeError, OverflowError) as exc:
            raise UserError(_('Select a saved expense to remove.')) from exc
        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        if self.env.cr.fetchone()[0] != 'opened':
            raise UserError(_('Open the POS session before recording an expense.'))
        Draft = self.env['sfya.pos.expense.draft'].sudo().with_company(self.company_id)
        draft = Draft.search([
            ('id', '=', draft_id), ('session_id', '=', self.id), ('state', '=', 'draft'),
        ], limit=1)
        if not draft:
            raise UserError(_('This expense draft is no longer available. Refresh and retry.'))
        with self.env.cr.savepoint():
            draft.unlink()
        return True

    def sfya_expense_post(self, token, cash_confirmed=False):
        """Turn every saved draft of this session into one submitted report.

        One ``hr.expense.sheet`` holds one ``hr.expense`` per draft row, a
        Cash Out statement line per Shop Cash row and the usual bridge bank
        payments once the report is posted. All writes share one savepoint so
        a failure leaves no partial batch behind. Retrying with the same token
        returns the report created by the first call.
        """
        self._sfya_expense_draft_access()
        try:
            token = str(UUID(str(token)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise UserError(_('Invalid posting request. Refresh and retry.')) from exc
        cash_confirmed = cash_confirmed is True
        currency = self.company_id.currency_id

        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        if self.env.cr.fetchone()[0] != 'opened':
            raise UserError(_('Open the POS session before posting expenses.'))
        # Lock the whole draft set: concurrent posts of this session serialize
        # and a retried token sees the rows the first call already posted.
        self.env.cr.execute(
            'SELECT id FROM sfya_pos_expense_draft WHERE session_id = %s ORDER BY id FOR UPDATE',
            [self.id],
        )
        draft_ids = [row[0] for row in self.env.cr.fetchall()]
        Draft = self.env['sfya.pos.expense.draft'].sudo().with_company(self.company_id)
        drafts = Draft.browse(draft_ids)
        drafts.invalidate_recordset()
        posted = drafts.filtered(lambda d: d.state == 'posted' and d.batch_token == token)
        if posted:
            report = posted[0].posted_sheet_id
            if not report:
                raise UserError(_('The report for this posting is no longer available.'))
            cash_total = sum(posted.filtered(lambda d: d.journal_id == self.cash_journal_id).mapped('amount'))
            return {
                'report_id': report.id, 'already': True, 'count': len(posted),
                'cash_total': cash_total,
            }
        drafts = drafts.filtered(lambda d: d.state == 'draft')
        if not drafts:
            raise UserError(_('There are no saved expense rows to post.'))

        cash_drafts = drafts.filtered(lambda d: d.journal_id == self.cash_journal_id)
        bank_drafts = drafts - cash_drafts
        if cash_drafts and not cash_confirmed:
            raise UserError(_('Confirm that cash was taken from the till.'))
        if bank_drafts.filtered(lambda d: not d.bank_reference or len(d.bank_reference) > 120):
            raise UserError(_('Enter the reference for every completed bank payment before posting.'))
        for draft in drafts:
            self._sfya_expense_draft_journal(draft.journal_id.id)
            self._sfya_expense_draft_product(draft.product_id.id)
        employee = self._sfya_expense_draft_employee()
        method = self._sfya_expense_draft_cash_method()
        totals_by_journal, cash_total = self._sfya_expense_totals(drafts)

        Expense = self.env['hr.expense'].sudo().with_company(self.company_id)
        with self.env.cr.savepoint():
            expenses = Expense
            expense_by_draft = {}
            for draft in drafts:
                expense = Expense.create({
                    'name': draft.description,
                    'employee_id': employee.id,
                    'company_id': self.company_id.id,
                    'product_id': draft.product_id.id,
                    'payment_mode': 'company_account',
                    'total_amount_currency': draft.amount,
                    'currency_id': currency.id,
                    'sfya_payment_source_journal_id': draft.journal_id.id,
                    'sfya_pilot_session_id': self.id,
                    'sfya_pilot_token': f'{token}:{draft.id}',
                    'sfya_pilot_submitter_id': self.env.user.id,
                    'sfya_pilot_bank_reference': (
                        draft.bank_reference if draft.journal_id != self.cash_journal_id else False
                    ),
                })
                if draft.journal_id == self.cash_journal_id:
                    line = self.env['account.bank.statement.line'].sudo().create(
                        self._prepare_account_bank_statement_line_vals(
                            self, -1, draft.amount, _('Expense: %s', draft.description),
                            {'translatedType': _('Cash Out')},
                        )
                    )
                    expense.write({
                        'pos_cash_session_id': self.id,
                        'sfya_pilot_cash_line_ids': [(4, line.id)],
                    })
                if draft.attachment_id:
                    attachment = draft.attachment_id.sudo().copy({
                        'res_model': 'hr.expense', 'res_id': expense.id,
                    })
                    expense.sudo()._message_set_main_attachment_id(attachment, force=True)
                expenses |= expense
                expense_by_draft[draft.id] = expense

            report = self.env['hr.expense.sheet'].sudo().with_company(self.company_id).create({
                'name': _('POS Expenses - %s', self.name),
                'employee_id': employee.id,
                'company_id': self.company_id.id,
                'payment_method_line_id': method.id,
                'expense_line_ids': [(6, 0, expenses.ids)],
            })
            report.action_submit_sheet()
            drafts.write({'state': 'posted', 'posted_sheet_id': report.id, 'batch_token': token})
            for draft in drafts:
                draft.write({'posted_expense_id': expense_by_draft[draft.id].id})
        return {
            'report_id': report.id, 'already': False, 'count': len(drafts),
            'expense_ids': expenses.ids, 'cash_total': cash_total,
        }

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
            ('sfya_pilot_reversal_line_ids', '=', False),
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

    def sfya_reverse_expense_cash(self, expense_id, expected_amount, reason):
        """Return the full cash amount of a rejected, unposted POS expense.

        Creates a compensating Cash In on this still-open session and keeps
        the original Cash Out line, its move, and its links untouched. The
        expense report is not refused here: an HR expense approver still
        refuses it under the normal hr_expense permissions.
        """
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('point_of_sale.group_pos_manager') or self.company_id != self.env.company:
            raise AccessError(_('Only a POS manager can reverse this cash expense.'))
        try:
            expense_id = int(expense_id)
            expected_amount = float(expected_amount)
            reason = reason.strip()
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise UserError(_('Enter a valid reversal reason.')) from exc
        if not isfinite(expected_amount) or not 0 < expected_amount <= 1e9 or not 0 < len(reason) <= 250:
            raise UserError(_('Enter a valid reversal reason.'))

        currency = self.company_id.currency_id
        expected_amount = currency.round(expected_amount)
        self.env.flush_all()
        self.env.cr.execute('SELECT state FROM pos_session WHERE id = %s FOR UPDATE', [self.id])
        session_state = self.env.cr.fetchone()[0]

        # Serialize against a concurrent correction/reversal for this expense.
        self.env.cr.execute('SELECT id FROM hr_expense WHERE id = %s FOR UPDATE', [expense_id])
        Expense = self.env['hr.expense'].sudo()
        Expense.browse(expense_id).invalidate_recordset()
        expense = Expense.search([
            ('id', '=', expense_id), ('sfya_pilot_session_id', '=', self.id),
            ('company_id', '=', self.company_id.id), ('sfya_pilot_cash_line_ids', '!=', False),
        ], limit=1)
        if not expense:
            raise UserError(_('Only POS cash expenses from this session can be reversed.'))
        if expense.sfya_pilot_reversal_line_ids:
            return {
                'amount': expense.total_amount_currency,
                'line_id': expense.sfya_pilot_reversal_line_ids[0].id,
                'already': True,
            }
        if session_state != 'opened':
            raise UserError(_('Cash reversals require the original open POS session. Do not reopen a closed session; contact Accounting.'))

        sheet = expense.sheet_id
        if not sheet or sheet.state not in ('submit', 'approve', 'cancel'):
            raise UserError(_('Only an unposted expense report can have its cash reversed. Contact Accounting to reverse a posted report.'))
        if sheet.sudo().account_move_ids.filtered(lambda move: move.state == 'posted'):
            raise UserError(_('This expense report is already posted. Contact Accounting to reverse it.'))

        amount = currency.round(expense.total_amount_currency)
        if amount <= 0 or not currency.is_zero(expected_amount - amount):
            raise UserError(_('The expense amount changed. Refresh and retry.'))
        cash_lines = expense.sfya_pilot_cash_line_ids
        if (cash_lines.pos_session_id != self
                or cash_lines.journal_id != self.cash_journal_id
                or not currency.is_zero(sum(cash_lines.mapped('amount')) + amount)):
            raise UserError(_('The linked POS cash movements do not match this expense.'))
        if cash_lines.filtered('is_reconciled'):
            raise UserError(_('A linked POS cash movement is already reconciled. Contact Accounting.'))
        if cash_lines.filtered(lambda line: line.move_id.state != 'posted'):
            raise UserError(_('A linked POS cash movement is not posted. Contact Accounting.'))

        with self.env.cr.savepoint():
            vals = self._prepare_account_bank_statement_line_vals(
                self, 1, amount,
                _('Expense reversal (%(user)s): %(reason)s', user=self.env.user.name, reason=reason),
                {'translatedType': _('Cash In')},
            )
            line = self.env['account.bank.statement.line'].sudo().create(vals)
            expense.write({
                'sfya_pilot_reversal_line_ids': [(4, line.id)],
                'sfya_pilot_reversal_reason': reason,
                'sfya_pilot_reversed_by_id': self.env.user.id,
                'sfya_pilot_reversed_at': fields.Datetime.now(),
            })
            sheet.sudo().message_post(body=_(
                'POS cash expense reversed: %(amount)s %(currency)s returned to %(session)s. '
                'Original cash movement(s) %(original)s retained; reversal Cash In %(reversal)s. '
                'Reason: %(reason)s',
                amount=amount, currency=currency.name, session=self.name,
                original=', '.join(str(line_id) for line_id in cash_lines.ids),
                reversal=line.id, reason=reason,
            ))
        return {'amount': amount, 'line_id': line.id, 'already': False}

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

    def _sfya_expense_draft_close_error(self):
        """Return a blocking message while unposted expense drafts remain."""
        self.ensure_one()
        count = self.env['sfya.pos.expense.draft'].sudo().search_count([
            ('session_id', '=', self.id), ('state', '=', 'draft'),
        ])
        if not count:
            return False
        return _(
            '%(count)s saved expense draft(s) must be posted or deleted before closing this session.',
            count=count,
        )

    def _cannot_close_session(self, bank_payment_method_diffs=None):
        self.ensure_one()
        error = self._sfya_expense_draft_close_error()
        if error:
            return {'successful': False, 'message': error, 'redirect': False}
        return super()._cannot_close_session(bank_payment_method_diffs)

    def action_pos_session_closing_control(self, balancing_account=False, amount_to_balance=0,
                                           bank_payment_method_diffs=None):
        for session in self:
            error = session._sfya_expense_draft_close_error()
            if error:
                raise UserError(error)
        return super().action_pos_session_closing_control(
            balancing_account, amount_to_balance, bank_payment_method_diffs,
        )

    def _validate_session(self, balancing_account=False, amount_to_balance=0,
                          bank_payment_method_diffs=None):
        self.ensure_one()
        error = self._sfya_expense_draft_close_error()
        if error:
            raise UserError(error)
        return super()._validate_session(balancing_account, amount_to_balance, bank_payment_method_diffs)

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
