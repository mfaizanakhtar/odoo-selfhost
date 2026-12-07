# Run only on the isolated SFYA database snapshot via Odoo shell.
assert env.cr.dbname == 'tea_reconcile_test'
from uuid import uuid4
from odoo.exceptions import AccessError

session = env['pos.session'].search([
    ('config_id.name', '=', 'SFYA'), ('state', '=', 'opened'),
], limit=1)
assert session, 'The isolated snapshot must have an open SFYA session'
category = env['account.move'].browse(3497).line_ids.expense_id.product_id
assert category

try:
    before = session.statement_line_ids
    payload = {
        'token': str(uuid4()), 'product_id': category.id, 'amount': 1000,
        'description': 'Isolated pilot retry verification',
        'journal_id': session.cash_journal_id.id, 'cash_confirmed': True,
    }
    session.config_id.sfya_pos_expense_enabled = False
    try:
        session.sfya_record_expense(payload)
    except AccessError:
        pass
    else:
        raise AssertionError('A disabled register accepted an expense')
    assert session.statement_line_ids == before
    session.config_id.sfya_pos_expense_enabled = True
    first = session.sfya_record_expense(payload)
    assert session.sfya_record_expense(payload) == first
    added = session.statement_line_ids - before
    assert len(added) == 1 and added.amount == -1000
    report = env['hr.expense.sheet'].browse(first['report_id'])
    assert report.state == 'submit' and not report.account_move_ids
finally:
    env.cr.rollback()
