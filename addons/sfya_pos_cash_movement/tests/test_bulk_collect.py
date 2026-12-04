from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon


@tagged('post_install', '-at_install', 'sfya_bulk_collect')
class TestBulkCollect(TestPointOfSaleCommon):

    def test_review_rollback_post_and_replay(self):
        self.pos_config.open_ui()
        session = self.pos_config.current_session_id
        session.state = 'opened'
        payment = self.env['account.payment']
        partners = self.env['res.partner'].create([
            {'name': 'Bulk Test A', 'customer_rank': 1},
            {'name': 'Bulk Test B', 'customer_rank': 1},
        ])
        journal = self.company_data['default_journal_bank']
        entries = [dict(partner_id=p.id, journal_id=journal.id, amount=25) for p in partners]
        domain = [('partner_id', 'in', partners.ids)]
        batch = payment.sfya_pos_review_bulk(session.id, entries)
        self.assertFalse(payment.search_count(domain))
        original = type(payment).sfya_pos_collect

        def fail_second(record, session_id, partner_id, amount, journal_id):
            if partner_id == partners[1].id:
                raise UserError('Simulated posting failure')
            return original(record, session_id, partner_id, amount, journal_id)

        with patch.object(type(payment), 'sfya_pos_collect', fail_second):
            with self.assertRaisesRegex(UserError, 'Bulk Test B'):
                payment.sfya_pos_post_bulk(session.id, batch['token'])
        self.assertFalse(payment.search_count(domain))
        result = payment.sfya_pos_post_bulk(session.id, batch['token'])
        self.assertEqual(len(result), 2)
        self.assertEqual(payment.sfya_pos_post_bulk(session.id, batch['token']), result)
        self.assertEqual(payment.search_count(domain), 2)
        duplicate = payment.sfya_pos_review_bulk(session.id, entries)
        self.assertTrue(all(row['duplicate'] for row in duplicate['rows']))
        with self.assertRaises(UserError):
            payment.sfya_pos_post_bulk(session.id, duplicate['token'])
        self.assertEqual(payment.search_count(domain), 2)
