from uuid import uuid4

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon


@tagged('post_install', '-at_install', 'sfya_pos_expense_reversal')
class TestPosExpenseReversal(TestPointOfSaleCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.groups_id |= (
            cls.env.ref('point_of_sale.group_pos_manager')
            | cls.env.ref('point_of_sale.group_pos_user')
        )
        cls.pos_config.sfya_pos_expense_enabled = True
        cls.pos_config.open_ui()
        cls.session = cls.pos_config.current_session_id
        cls.session.set_opening_control(0, None)
        cls.employee = cls.env['hr.employee'].create({
            'name': 'POS Expense Reversal Tester',
            'user_id': cls.env.user.id,
            'company_id': cls.env.company.id,
        })
        cls.outstanding_account = cls.env['account.account'].create({
            'name': 'POS Expense Reversal Outstanding',
            'code': 'XOUTTEST',
            'account_type': 'asset_current',
            'reconcile': True,
            'company_ids': [(6, 0, cls.env.company.ids)],
        })
        cls.env.company.expense_outstanding_account_id = cls.outstanding_account
        cls.expense_product = cls.env['product.product'].create({
            'name': 'POS Reversal Test Expense',
            'can_be_expensed': True,
            'standard_price': 0.0,
            'company_id': cls.env.company.id,
        })
        cash_journal = cls.session.cash_journal_id
        method = cash_journal.outbound_payment_method_line_ids.filtered(lambda line: line.code == 'manual')[:1]
        if not method:
            method = cls.env['account.payment.method.line'].create({
                'name': 'Manual',
                'payment_method_id': cls.env.ref('account.account_payment_method_manual_out').id,
                'journal_id': cash_journal.id,
            })
        method.payment_account_id = cls.outstanding_account

    def _record_expense(self, amount=100.0):
        result = self.session.sfya_record_expense({
            'token': str(uuid4()),
            'product_id': self.expense_product.id,
            'amount': amount,
            'description': 'Reversal test expense',
            'journal_id': self.session.cash_journal_id.id,
            'cash_confirmed': True,
        })
        report = self.env['hr.expense.sheet'].browse(result['report_id'])
        self.assertEqual(len(report.expense_line_ids), 1)
        return report, report.expense_line_ids

    def test_reverse_retains_original_and_returns_full_cash(self):
        report, expense = self._record_expense()
        original = expense.sfya_pilot_cash_line_ids
        self.assertEqual(len(original), 1)
        self.assertEqual(original.amount, -100.0)
        original_move = original.move_id
        self.assertEqual(original_move.state, 'posted')
        original_lines = original_move.line_ids
        snapshot = [
            (line.id, line.account_id.id, line.debit, line.credit)
            for line in original_lines
        ]

        result = self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )
        reversal = self.env['account.bank.statement.line'].browse(result['line_id'])

        self.assertEqual(reversal.amount, 100.0)
        self.assertEqual(reversal.pos_session_id, self.session)
        self.assertEqual(reversal.journal_id, self.session.cash_journal_id)
        self.assertEqual(result['amount'], 100.0)
        self.assertFalse(result['already'])
        self.assertEqual(report.state, 'submit')

        # The original cash journal entry is untouched and still posted.
        self.assertEqual(original.exists(), original)
        self.assertEqual(original.amount, -100.0)
        self.assertEqual(original.move_id, original_move)
        self.assertEqual(original_move.state, 'posted')
        self.assertEqual(
            [(line.id, line.account_id.id, line.debit, line.credit) for line in original_move.line_ids],
            snapshot,
        )

        # Audit fields and net-zero cash/suspense.
        self.assertEqual(expense.sfya_pilot_reversal_line_ids, reversal)
        self.assertEqual(expense.sfya_pilot_reversal_reason, 'Receipt is invalid')
        self.assertEqual(expense.sfya_pilot_reversed_by_id, self.env.user)
        self.assertTrue(expense.sfya_pilot_reversed_at)
        suspense_lines = (original | reversal).mapped('move_id.line_ids').filtered(
            lambda line: line.account_id == self.session.cash_journal_id.suspense_account_id
        )
        self.assertAlmostEqual(sum(suspense_lines.mapped('balance')), 0.0, places=2)
        self.assertAlmostEqual(
            sum(self.session.statement_line_ids.mapped('amount')), 0.0, places=2,
        )

        # Retrying returns the same reversal instead of creating another one.
        again = self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Retry',
        )
        self.assertTrue(again['already'])
        self.assertEqual(again['line_id'], reversal.id)
        self.assertEqual(expense.sfya_pilot_reversal_line_ids, reversal)
        self.assertEqual(self.session.statement_line_ids.filtered(lambda line: line.amount > 0), reversal)

    def test_expense_options_lists_then_hides_reversed_expense(self):
        report, expense = self._record_expense()
        options = self.session.sfya_expense_options()
        self.assertEqual([row['id'] for row in options['reversals']], expense.ids)
        self.assertEqual([row['id'] for row in options['corrections']], expense.ids)

        self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )
        options = self.session.sfya_expense_options()
        self.assertFalse(options['reversals'])
        self.assertFalse(options['corrections'])

    def test_refusal_requires_reversal_then_succeeds(self):
        report, expense = self._record_expense()

        with self.assertRaisesRegex(UserError, 'Reverse the cash movement first'):
            report._do_refuse('Receipt is invalid')
        self.assertEqual(report.state, 'submit')

        self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )
        report._do_refuse('Receipt is invalid')

        self.assertEqual(report.state, 'cancel')
        self.assertEqual(expense.state, 'refused')

    def test_approval_and_posting_are_blocked_after_reversal(self):
        report, expense = self._record_expense()
        self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )

        with self.assertRaisesRegex(UserError, 'reversed POS cash expense'):
            report._do_approve()
        with self.assertRaisesRegex(UserError, 'reversed POS cash expense'):
            report.action_sheet_move_post()
        self.assertFalse(report.account_move_ids)

    def test_correction_is_blocked_after_reversal(self):
        report, expense = self._record_expense()
        self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )

        with self.assertRaises(UserError):
            self.session.sfya_correct_expense_cash(
                expense.id, expense.total_amount_currency, 50.0, 'Try to change it',
            )

    def test_already_reversed_expense_survives_session_close(self):
        report, expense = self._record_expense()
        first = self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Receipt is invalid',
        )
        self.session.state = 'closed'

        again = self.session.sfya_reverse_expense_cash(
            expense.id, expense.total_amount_currency, 'Retry after close',
        )
        self.assertTrue(again['already'])
        self.assertEqual(again['line_id'], first['line_id'])

    def test_closed_session_is_not_changed(self):
        report, expense = self._record_expense()
        original = expense.sfya_pilot_cash_line_ids
        before_lines = self.session.statement_line_ids
        before_cash = self.session.cash_real_transaction
        before_move = self.session.move_id

        self.session.state = 'closed'
        with self.assertRaisesRegex(UserError, 'original open POS session'):
            self.session.sfya_reverse_expense_cash(
                expense.id, expense.total_amount_currency, 'Too late',
            )

        self.assertEqual(self.session.statement_line_ids, before_lines)
        self.assertEqual(self.session.cash_real_transaction, before_cash)
        self.assertEqual(self.session.move_id, before_move)
        self.assertEqual(original.move_id.state, 'posted')
        self.assertFalse(expense.sfya_pilot_reversal_line_ids)

    def test_posted_expense_cannot_be_reversed(self):
        report, expense = self._record_expense()
        report._do_approve()
        report.action_sheet_move_post()
        self.assertIn(report.state, ('post', 'done'))

        with self.assertRaisesRegex(UserError, 'unposted expense report'):
            self.session.sfya_reverse_expense_cash(
                expense.id, expense.total_amount_currency, 'Too late',
            )
        self.assertFalse(expense.sfya_pilot_reversal_line_ids)
