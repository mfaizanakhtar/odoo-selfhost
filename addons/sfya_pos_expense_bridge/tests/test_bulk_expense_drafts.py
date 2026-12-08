from base64 import b64encode
from unittest.mock import patch
from uuid import uuid4

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon


@tagged('post_install', '-at_install', 'sfya_pos_expense_bulk')
class TestPosBulkExpenseDrafts(TestPointOfSaleCommon):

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
            'name': 'POS Bulk Expense Tester',
            'user_id': cls.env.user.id,
            'company_id': cls.env.company.id,
        })
        cls.outstanding_account = cls.env['account.account'].create({
            'name': 'POS Bulk Expense Outstanding',
            'code': 'XBULKTEST',
            'account_type': 'asset_current',
            'reconcile': True,
            'company_ids': [(6, 0, cls.env.company.ids)],
        })
        cls.env.company.expense_outstanding_account_id = cls.outstanding_account
        cls.expense_product = cls.env['product.product'].create({
            'name': 'POS Bulk Test Expense',
            'can_be_expensed': True,
            'standard_price': 0.0,
            'company_id': cls.env.company.id,
        })
        cash_journal = cls.session.cash_journal_id
        cls.cash_journal = cash_journal
        method = cash_journal.outbound_payment_method_line_ids.filtered(
            lambda line: line.code == 'manual'
        )[:1]
        if not method:
            method = cls.env['account.payment.method.line'].create({
                'name': 'Manual',
                'payment_method_id': cls.env.ref('account.account_payment_method_manual_out').id,
                'journal_id': cash_journal.id,
            })
        method.payment_account_id = cls.outstanding_account
        cls.bank_journal = cls.bank_payment_method.journal_id

    def _save(self, amount, journal=None, description='Bulk expense', reference='', **kwargs):
        return self.session.sfya_expense_save({
            'product_id': self.expense_product.id,
            'description': description,
            'amount': amount,
            'journal_id': (journal or self.cash_journal).id,
            'bank_reference': reference,
            **kwargs,
        })

    def _receipt(self, name='receipt.pdf', content=b'%PDF-1.4\n% bulk test\n'):
        return {'name': name, 'data': b64encode(content).decode()}

    def _counts(self):
        return {
            'expenses': self.env['hr.expense'].search_count([]),
            'sheets': self.env['hr.expense.sheet'].search_count([]),
            'statements': self.env['account.bank.statement.line'].search_count([]),
            'moves': self.env['account.move'].search_count([]),
        }

    def test_save_creates_only_editable_drafts(self):
        before = self._counts()
        cash_before = self.session.cash_real_transaction
        result = self._save(100.0, description='Fuel')
        draft = self.env['sfya.pos.expense.draft'].browse(result['id'])

        self.assertEqual(draft.state, 'draft')
        self.assertEqual(draft.amount, 100.0)
        self.assertEqual(draft.company_id, self.env.company)
        self.assertEqual(draft.currency_id, self.env.company.currency_id)
        self.assertEqual(draft.created_by_id, self.env.user)
        self.assertEqual(self._counts(), before)
        self.assertEqual(self.session.cash_real_transaction, cash_before)
        self.assertFalse(self.session.statement_line_ids)

    def test_list_returns_saved_rows_and_totals(self):
        self._save(100.0, description='Fuel')
        self._save(50.0, journal=self.bank_journal, description='Courier', reference='HBL-1')
        listing = self.session.sfya_expense_draft_list()

        self.assertEqual(len(listing['drafts']), 2)
        self.assertEqual(listing['cash_total'], 100.0)
        self.assertEqual(listing['totals'][self.cash_journal.id], 100.0)
        self.assertEqual(listing['totals'][self.bank_journal.id], 50.0)
        self.assertEqual(
            [row['description'] for row in listing['drafts']], ['Fuel', 'Courier'],
        )
        row = listing['drafts'][1]
        self.assertEqual(row['bank_reference'], 'HBL-1')
        self.assertFalse(row['has_receipt'])

    def test_edit_and_delete_existing_draft(self):
        draft_id = self._save(100.0, description='Fuel')['id']
        self._save(120.0, description='Fuel refill', id=draft_id)

        drafts = self.env['sfya.pos.expense.draft'].search([('session_id', '=', self.session.id)])
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts.amount, 120.0)
        self.assertEqual(drafts.description, 'Fuel refill')

        self.assertTrue(self.session.sfya_expense_draft_delete(draft_id))
        self.assertFalse(drafts.exists())
        with self.assertRaisesRegex(UserError, 'no longer available'):
            self.session.sfya_expense_draft_delete(draft_id)

    def test_receipt_is_validated_and_replaced_in_place(self):
        draft_id = self._save(100.0, receipt=self._receipt())['id']
        draft = self.env['sfya.pos.expense.draft'].browse(draft_id)
        attachment = draft.attachment_id
        self.assertEqual(attachment.name, 'receipt.pdf')
        self.assertEqual(attachment.res_model, 'sfya.pos.expense.draft')
        self.assertEqual(attachment.res_id, draft.id)

        self._save(100.0, id=draft_id, receipt=self._receipt('replacement.png', b'\x89PNG\r\n\x1a\nnew'))
        self.assertEqual(draft.attachment_id, attachment)
        self.assertEqual(attachment.name, 'replacement.png')
        self.assertEqual(
            self.env['ir.attachment'].search_count([
                ('res_model', '=', 'sfya.pos.expense.draft'), ('res_id', '=', draft.id),
            ]),
            1,
        )
        with self.assertRaisesRegex(UserError, 'PDF, JPG or PNG'):
            self._save(100.0, id=draft_id, receipt={'name': 'bad.txt', 'data': b64encode(b'plain').decode()})

    def test_post_creates_one_sheet_cash_outs_and_bank_rows(self):
        self._save(100.0, description='Fuel')
        self._save(50.0, description='Parking')
        self._save(75.0, journal=self.bank_journal, description='Courier', reference='MEEZAN-77')
        result = self.session.sfya_expense_post(str(uuid4()), True)

        report = self.env['hr.expense.sheet'].browse(result['report_id'])
        self.assertFalse(result['already'])
        self.assertEqual(result['count'], 3)
        self.assertEqual(len(report.expense_line_ids), 3)
        self.assertEqual(report.state, 'submit')
        self.assertAlmostEqual(sum(report.expense_line_ids.mapped('total_amount_currency')), 225.0, places=2)

        cash_expenses = report.expense_line_ids.filtered(
            lambda expense: expense.sfya_payment_source_journal_id == self.cash_journal
        )
        bank_expenses = report.expense_line_ids - cash_expenses
        self.assertEqual(len(cash_expenses), 2)
        self.assertEqual(len(bank_expenses), 1)
        self.assertEqual(len(self.session.statement_line_ids), 2)
        self.assertAlmostEqual(sum(self.session.statement_line_ids.mapped('amount')), -150.0, places=2)
        self.assertTrue(all(len(expense.sfya_pilot_cash_line_ids) == 1 for expense in cash_expenses))
        self.assertFalse(bank_expenses.sfya_pilot_cash_line_ids)
        self.assertEqual(bank_expenses.sfya_pilot_bank_reference, 'MEEZAN-77')
        self.assertTrue(all(expense.sfya_pilot_session_id == self.session for expense in report.expense_line_ids))

        drafts = self.env['sfya.pos.expense.draft'].search([('session_id', '=', self.session.id)])
        self.assertEqual(set(drafts.mapped('state')), {'posted'})
        self.assertEqual(drafts.mapped('posted_sheet_id'), report)
        self.assertTrue(all(drafts.mapped('posted_expense_id')))
        self.assertEqual(len(set(drafts.mapped('batch_token'))), 1)

    def test_receipt_is_attached_to_posted_expense(self):
        result = self._save(100.0, receipt=self._receipt())['id']
        self.assertTrue(result)
        posted = self.session.sfya_expense_post(str(uuid4()), True)
        report = self.env['hr.expense.sheet'].browse(posted['report_id'])
        expense = report.expense_line_ids
        self.assertEqual(len(expense.attachment_ids), 1)
        self.assertEqual(expense.message_main_attachment_id, expense.attachment_ids)
        self.assertEqual(expense.attachment_ids.res_model, 'hr.expense')
        self.assertEqual(expense.attachment_ids.res_id, expense.id)

    def test_post_is_idempotent_per_token(self):
        self._save(100.0)
        token = str(uuid4())
        first = self.session.sfya_expense_post(token, True)
        counts = self._counts()
        second = self.session.sfya_expense_post(token, True)

        self.assertFalse(first['already'])
        self.assertTrue(second['already'])
        self.assertEqual(second['report_id'], first['report_id'])
        self.assertEqual(self._counts(), counts)
        self.assertEqual(len(self.session.statement_line_ids), 1)

    def test_cash_confirmation_is_required(self):
        self._save(100.0)
        before = self._counts()
        with self.assertRaisesRegex(UserError, 'Confirm that cash'):
            self.session.sfya_expense_post(str(uuid4()), False)
        self.assertEqual(self._counts(), before)
        self.assertFalse(self.session.statement_line_ids)

    def test_bank_reference_is_required_at_post(self):
        draft_id = self._save(75.0, journal=self.bank_journal, reference='')['id']
        with self.assertRaisesRegex(UserError, 'reference for every completed bank payment'):
            self.session.sfya_expense_post(str(uuid4()), True)
        self.assertEqual(
            self.env['sfya.pos.expense.draft'].browse(draft_id).state, 'draft',
        )
        self._save(75.0, journal=self.bank_journal, reference='HMB-42', id=draft_id)
        result = self.session.sfya_expense_post(str(uuid4()), True)
        report = self.env['hr.expense.sheet'].browse(result['report_id'])
        self.assertEqual(report.expense_line_ids.sfya_pilot_bank_reference, 'HMB-42')
        self.assertFalse(self.session.statement_line_ids)

    def test_close_is_blocked_with_drafts_then_allowed_after_post(self):
        self._save(100.0)
        with self.assertRaisesRegex(UserError, 'must be posted or deleted'):
            self.session.action_pos_session_closing_control()
        result = self.session.close_session_from_ui()
        self.assertFalse(result['successful'])
        self.assertIn('must be posted or deleted', result['message'])

        self.session.sfya_expense_post(str(uuid4()), True)
        self.assertFalse(self.session._sfya_expense_draft_close_error())
        self.session.cash_register_balance_end_real = self.session.cash_register_balance_end
        result = self.session.close_session_from_ui()
        self.assertTrue(result.get('successful'), result)
        self.assertEqual(self.session.state, 'closed')

    def test_failed_post_rolls_back_the_whole_batch(self):
        self._save(100.0)
        self._save(50.0)
        before = self._counts()
        Draft = type(self.env['sfya.pos.expense.draft'])
        original_write = Draft.write

        def failing_write(records, vals):
            if vals.get('state') == 'posted':
                raise UserError('Simulated failure after the report was submitted.')
            return original_write(records, vals)

        with patch.object(Draft, 'write', failing_write):
            with self.assertRaisesRegex(UserError, 'Simulated failure'):
                self.session.sfya_expense_post(str(uuid4()), True)

        self.assertEqual(self._counts(), before)
        self.assertFalse(self.session.statement_line_ids)
        drafts = self.env['sfya.pos.expense.draft'].search([('session_id', '=', self.session.id)])
        self.assertEqual(set(drafts.mapped('state')), {'draft'})

    def test_cross_session_and_company_isolation(self):
        own_id = self._save(100.0, description='Own session row')['id']
        other_config = self.pos_config.copy({'name': 'Bulk Expense Other Register'})
        other_session = self.env['pos.session'].create({
            'config_id': other_config.id,
            'user_id': self.env.user.id,
        })
        other_draft = self.env['sfya.pos.expense.draft'].sudo().create({
            'session_id': other_session.id,
            'company_id': self.env.company.id,
            'product_id': self.expense_product.id,
            'description': 'Other session row',
            'amount': 90.0,
            'journal_id': self.cash_journal.id,
        })

        listing = self.session.sfya_expense_draft_list()
        self.assertEqual([row['id'] for row in listing['drafts']], [own_id])
        with self.assertRaisesRegex(UserError, 'no longer available'):
            self.session.sfya_expense_draft_delete(other_draft.id)
        with self.assertRaisesRegex(UserError, 'no longer available'):
            self._save(90.0, id=other_draft.id)

        result = self.session.sfya_expense_post(str(uuid4()), True)
        self.assertEqual(result['count'], 1)
        self.assertTrue(other_draft.exists())
        self.assertEqual(other_draft.state, 'draft')

        other_company = self.company_data_2['company']
        company_user = new_test_user(
            self.env, login='sfya_bulk_company2', name='Bulk Company Two',
            groups='base.group_user,point_of_sale.group_pos_user',
            company_id=other_company.id,
        )
        company_user.company_ids = [(6, 0, other_company.ids)]
        self.assertEqual(
            self.env['sfya.pos.expense.draft'].with_user(company_user).search_count([]), 0,
        )
        with self.assertRaises(AccessError):
            self.session.with_user(company_user).sfya_expense_draft_list()
        with self.assertRaises(AccessError):
            self.session.with_user(company_user).sfya_expense_save({
                'product_id': self.expense_product.id,
                'description': 'Foreign company row',
                'amount': 10.0,
                'journal_id': self.cash_journal.id,
            })

    def test_non_pos_user_is_denied(self):
        plain_user = new_test_user(
            self.env, login='sfya_bulk_no_pos', name='No POS',
            groups='base.group_user', company_id=self.env.company.id,
        )
        self._save(100.0)
        session = self.session.with_user(plain_user)
        with self.assertRaises(AccessError):
            session.sfya_expense_draft_list()
        with self.assertRaises(AccessError):
            session.sfya_expense_save({
                'product_id': self.expense_product.id,
                'description': 'Denied',
                'amount': 10.0,
                'journal_id': self.cash_journal.id,
            })
        with self.assertRaises(AccessError):
            session.sfya_expense_post(str(uuid4()), True)
        with self.assertRaises(AccessError):
            session.sfya_expense_draft_delete(
                self.env['sfya.pos.expense.draft'].search([], limit=1).id,
            )
