from odoo import _, models
from odoo.exceptions import UserError


class HrExpenseSheet(models.Model):
    _inherit = 'hr.expense.sheet'

    def _sfya_check_linked_cash(self):
        if self.sudo().expense_line_ids.filtered('sfya_pilot_cash_line_ids'):
            raise UserError(_('This report has a linked POS cash movement. Do not reset or delete it; refuse it only after its cash movement has been reversed with its audit trail intact.'))

    def _sfya_unreversed_cash_expenses(self):
        return self.sudo().expense_line_ids.filtered(
            lambda expense: expense.sfya_pilot_cash_line_ids and not expense.sfya_pilot_reversal_line_ids
        )

    def _sfya_check_reversed_cash(self):
        if self.sudo().expense_line_ids.filtered('sfya_pilot_reversal_line_ids'):
            raise UserError(_('This report contains a reversed POS cash expense. It cannot be approved or posted; refuse it instead.'))

    def _do_reset_approval(self):
        self._sfya_check_linked_cash()
        return super()._do_reset_approval()

    def _do_refuse(self, reason):
        if self._sfya_unreversed_cash_expenses():
            raise UserError(_('This report has a linked POS cash movement. Reverse the cash movement first, then refuse the report.'))
        return super()._do_refuse(reason)

    def _do_approve(self):
        self._sfya_check_reversed_cash()
        return super()._do_approve()

    def unlink(self):
        self._sfya_check_linked_cash()
        return super().unlink()

    def _compute_state(self):
        # `state` is a stored compute that flips to 'done' when the entries
        # are posted (company_account) / payment registered. Direct write()
        # hooks don't fire on recomputes, so we wrap the compute instead.
        prev = {s.id: s.state for s in self}
        super()._compute_state()
        for sheet in self:
            if prev.get(sheet.id) != 'done' and sheet.state == 'done':
                sheet._sfya_push_pos_cash_out()
                sheet._sfya_pay_bank_expenses()

    def action_sheet_move_post(self):
        self._sfya_check_reversed_cash()
        result = super().action_sheet_move_post()
        for sheet in self:
            expenses = sheet.expense_line_ids.sudo().filtered('sfya_pilot_cash_line_ids')
            if not expenses:
                continue
            payments = self.env['account.payment'].sudo().search([
                ('move_id', 'in', sheet.account_move_ids.ids),
            ])
            currency = sheet.company_id.currency_id
            for expense in expenses:
                # Company-paid reports create one payment per expense line, so
                # pair each cash expense with the payment carrying its own
                # expense_id. This keeps single-expense legacy reports working
                # and also supports one bulk report with many cash rows.
                payment = payments.filtered(
                    lambda p: p.move_id.line_ids.expense_id == expense
                )
                if len(payment) != 1:
                    raise UserError(_('The linked POS cash movements do not match this expense.'))
                outstanding = payment._seek_for_lines()[0]
                cash_lines = expense.sfya_pilot_cash_line_ids
                if payment.is_matched and all(cash_lines.mapped('is_reconciled')):
                    continue
                if (len(outstanding) != 1 or outstanding.reconciled
                        or cash_lines.pos_session_id != expense.sfya_pilot_session_id
                        or cash_lines.journal_id != payment.journal_id
                        or not currency.is_zero(sum(cash_lines.mapped('amount')) - outstanding.balance)):
                    raise UserError(_('The linked POS cash movements do not match this expense.'))
                counterparts = self.env['account.move.line'].sudo()
                for line in cash_lines:
                    _, suspense, _ = line._seek_for_lines()
                    if line.is_reconciled or len(suspense) != 1:
                        raise UserError(_('A linked POS cash movement is not available for matching.'))
                    suspense.write({'account_id': outstanding.account_id.id})
                    counterparts |= suspense
                (counterparts | outstanding).reconcile()
        return result

    def _sfya_push_pos_cash_out(self):
        """Mirror POS-cash-routed expense lines as POS Cash Out on open session.

        Only affects lines where affects_pos_cash is True (i.e. Payment
        Source is the POS cash journal). Either creates a cash-out on a
        currently open session or queues it (pos_cash_pending) for the next
        session opening.
        """
        self.ensure_one()
        flagged = self.expense_line_ids.filtered(
            lambda e: e.affects_pos_cash and not e.pos_cash_session_id
        )
        if not flagged:
            return

        session = self.env['pos.session'].sudo().search(
            [('state', '=', 'opened')],
            limit=1,
            order='start_at desc',
        )

        if not session:
            flagged.write({'pos_cash_pending': True})
            return

        for exp in flagged:
            session.try_cash_in_out(
                'out',
                exp.total_amount_currency,
                'Expense: %s' % (exp.name or ''),
                {'translatedType': 'Cash Out'},
            )
            exp.write({
                'pos_cash_session_id': session.id,
                'pos_cash_pending': False,
            })

    def _sfya_pay_bank_expenses(self):
        """Post a reconciled bank entry for each bank-routed company expense."""
        self.ensure_one()
        bank_lines = self.expense_line_ids.filtered(
            lambda e: e.payment_mode == 'company_account'
            and not e.affects_pos_cash
            and e.sfya_payment_source_journal_id
            and not e.sfya_bank_move_id
        )
        for exp in bank_lines:
            exp._sfya_create_bank_payment_move()
