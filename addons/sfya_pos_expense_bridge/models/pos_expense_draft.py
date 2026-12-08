from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class SfyaPosExpenseDraft(models.Model):
    _name = 'sfya.pos.expense.draft'
    _description = 'POS Expense Draft'
    _order = 'id'
    _check_company_auto = True

    session_id = fields.Many2one(
        'pos.session', string='POS Session', required=True,
        ondelete='cascade', index=True, check_company=True,
    )
    company_id = fields.Many2one(
        'res.company', string='Company', required=True, index=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        'res.currency', string='Currency', related='company_id.currency_id',
        store=True, readonly=True,
    )
    product_id = fields.Many2one(
        'product.product', string='Category', required=True,
        ondelete='restrict', check_company=True,
    )
    description = fields.Char(string='Description', required=True)
    amount = fields.Monetary(
        string='Amount', required=True, currency_field='currency_id',
    )
    journal_id = fields.Many2one(
        'account.journal', string='Payment Source', required=True,
        ondelete='restrict', check_company=True,
    )
    bank_reference = fields.Char(string='Bank Reference', copy=False)
    attachment_id = fields.Many2one(
        'ir.attachment', string='Receipt', ondelete='set null', copy=False,
    )
    state = fields.Selection(
        selection=[('draft', 'Draft'), ('posted', 'Posted')],
        string='Status', required=True, default='draft', index=True, copy=False,
    )
    created_by_id = fields.Many2one(
        'res.users', string='Created By', copy=False, readonly=True,
        default=lambda self: self.env.user,
    )
    posted_expense_id = fields.Many2one(
        'hr.expense', string='Expense', copy=False, readonly=True,
    )
    posted_sheet_id = fields.Many2one(
        'hr.expense.sheet', string='Expense Report', copy=False, readonly=True,
    )
    batch_token = fields.Char(string='Posting Batch', copy=False, index=True)

    _sql_constraints = [
        ('sfya_pos_expense_draft_amount_positive', 'CHECK(amount > 0)',
         'The expense amount must be positive.'),
    ]

    _sfya_protected_fields = frozenset({
        'state', 'created_by_id', 'posted_expense_id', 'posted_sheet_id', 'batch_token',
    })

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and (
            any(self._sfya_protected_fields.intersection(vals) for vals in vals_list)
            or any(f'default_{key}' in self.env.context for key in self._sfya_protected_fields)
        ):
            raise AccessError(_('POS expense draft audit fields are managed by the POS workflow.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and self._sfya_protected_fields.intersection(vals):
            raise AccessError(_('POS expense draft audit fields are managed by the POS workflow.'))
        return super().write(vals)

    def unlink(self):
        attachments = self.sudo().mapped('attachment_id')
        result = super().unlink()
        attachments.exists().unlink()
        return result
