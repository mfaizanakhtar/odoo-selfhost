/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { ControlButtons } from "@point_of_sale/app/screens/product_screen/control_buttons/control_buttons";

const MAX_RECEIPT_SIZE = 5 * 1024 * 1024;

class ExpenseDialog extends Component {
    static template = "sfya_pos_expense_bridge.ExpenseDialog";
    static components = { Dialog };
    static props = ["options", "close"];

    setup() {
        this.pos = useService("pos");
        this.postToken = crypto.randomUUID();
        this.receipts = {};
        this.rowSequence = 0;
        this.state = useState({
            loading: true,
            busy: false,
            error: "",
            products: [],
            journals: [],
            cashId: false,
            rows: [],
            review: false,
            confirmCash: false,
            postError: "",
            report: false,
        });
        this.correction = useState({ id: "", amount: "", reason: "", confirmed: false, error: "", done: false });
        this.reversal = useState({ id: "", reason: "", confirmed: false, error: "", done: false });
        onWillStart(() => this.load());
    }

    get cashTotal() {
        return this.state.rows
            .filter((row) => this.isCashRow(row))
            .reduce((total, row) => total + (Number(row.amount) || 0), 0);
    }

    get savedRows() {
        return this.state.rows.filter((row) => row.id);
    }

    get anyDirty() {
        return this.state.rows.some((row) => this.isDirty(row));
    }

    get totals() {
        const totals = new Map();
        for (const row of this.state.rows) {
            const journalId = Number(row.journal_id);
            if (!journalId) {
                continue;
            }
            totals.set(journalId, (totals.get(journalId) || 0) + (Number(row.amount) || 0));
        }
        return this.state.journals
            .filter((journal) => totals.has(journal.id))
            .map((journal) => ({ id: journal.id, name: journal.name, amount: totals.get(journal.id) }));
    }

    formatAmount(value) {
        return (Number(value) || 0).toFixed(2);
    }

    journalName(journalId) {
        const journal = this.state.journals.find((row) => row.id === Number(journalId));
        return journal ? journal.name : "";
    }

    productName(productId) {
        const product = this.state.products.find((row) => row.id === Number(productId));
        return product ? product.display_name : "";
    }

    isCashRow(row) {
        return Number(row.journal_id) === this.state.cashId;
    }

    hasPendingReceipt(row) {
        return Boolean(row.pending_receipt);
    }

    newKey() {
        this.rowSequence += 1;
        return `new-${this.rowSequence}`;
    }

    snapshot(row) {
        return JSON.stringify([
            Number(row.product_id) || 0,
            (row.description || "").trim(),
            Number(row.amount) || 0,
            Number(row.journal_id) || 0,
            (row.bank_reference || "").trim(),
        ]);
    }

    isDirty(row) {
        if (!row.id) {
            return true;
        }
        if (this.receipts[row.key]) {
            return true;
        }
        return this.snapshot(row) !== row.saved;
    }

    errorMessage(error, fallback) {
        return error?.data?.message || error?.message || fallback;
    }

    async load() {
        try {
            const result = await this.pos.data.call("pos.session", "sfya_expense_draft_list", [
                [this.pos.session.id],
            ]);
            this.state.products = result.products;
            this.state.journals = result.journals;
            this.state.cashId = result.cash_id;
            this.state.rows = result.drafts.map((row) => this.rowFromDraft(row));
        } catch (error) {
            this.state.error = this.errorMessage(error, "Could not load the saved expenses.");
        } finally {
            this.state.loading = false;
        }
    }

    rowFromDraft(draft) {
        const row = {
            key: `draft-${draft.id}`,
            id: draft.id,
            product_id: draft.product_id || "",
            description: draft.description || "",
            amount: draft.amount,
            journal_id: draft.journal_id,
            bank_reference: draft.bank_reference || "",
            has_receipt: Boolean(draft.has_receipt),
            pending_receipt: false,
            error: "",
        };
        row.saved = this.snapshot(row);
        return row;
    }

    addRow() {
        this.state.rows.push({
            key: this.newKey(),
            id: false,
            product_id: "",
            description: "",
            amount: "",
            journal_id: this.state.cashId || "",
            bank_reference: "",
            has_receipt: false,
            pending_receipt: false,
            error: "",
            saved: false,
        });
        this.state.review = false;
    }

    async removeRow(row) {
        if (this.state.busy) {
            return;
        }
        this.state.error = "";
        if (!row.id) {
            this.state.rows = this.state.rows.filter((candidate) => candidate.key !== row.key);
            return;
        }
        this.state.busy = true;
        try {
            await this.pos.data.call("pos.session", "sfya_expense_draft_delete", [
                [this.pos.session.id],
                row.id,
            ]);
            delete this.receipts[row.key];
            this.state.rows = this.state.rows.filter((candidate) => candidate.key !== row.key);
            this.state.review = false;
        } catch (error) {
            row.error = this.errorMessage(error, "Could not remove this saved expense.");
        } finally {
            this.state.busy = false;
        }
    }

    selectReceipt(row, event) {
        const file = event.target.files && event.target.files[0];
        row.error = "";
        if (!file) {
            return;
        }
        if (file.size > MAX_RECEIPT_SIZE) {
            row.error = "Choose a receipt up to 5 MB.";
            return;
        }
        this.receipts[row.key] = file;
        row.pending_receipt = true;
    }

    async receiptPayload(file) {
        const data = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onerror = reject;
            reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
            reader.readAsDataURL(file);
        });
        return { name: file.name, data };
    }

    validateRow(row) {
        if (!Number(row.product_id)) {
            row.error = "Select a category.";
        } else if (!(row.description || "").trim()) {
            row.error = "Enter a description.";
        } else if (!(Number(row.amount) > 0)) {
            row.error = "Enter an amount above zero.";
        } else if (!Number(row.journal_id)) {
            row.error = "Select a payment source.";
        } else {
            row.error = "";
        }
        return !row.error;
    }

    async save() {
        if (this.state.busy) {
            return false;
        }
        this.state.error = "";
        this.state.postError = "";
        const dirty = this.state.rows.filter((row) => this.isDirty(row));
        if (!dirty.length) {
            return true;
        }
        if (!dirty.every((row) => this.validateRow(row))) {
            this.state.error = "Complete every changed row before saving.";
            return false;
        }
        this.state.busy = true;
        try {
            for (const row of dirty) {
                const payload = {
                    product_id: Number(row.product_id),
                    description: row.description,
                    amount: row.amount,
                    journal_id: Number(row.journal_id),
                    bank_reference: row.bank_reference || "",
                };
                if (row.id) {
                    payload.id = row.id;
                }
                const file = this.receipts[row.key];
                if (file) {
                    payload.receipt = await this.receiptPayload(file);
                }
                try {
                    await this.pos.data.call("pos.session", "sfya_expense_save", [
                        [this.pos.session.id],
                        payload,
                    ]);
                } catch (error) {
                    row.error = this.errorMessage(error, "Could not save this row. Retry that row.");
                    this.state.error = row.error;
                    return false;
                }
                delete this.receipts[row.key];
                row.pending_receipt = false;
            }
            await this.load();
            return true;
        } finally {
            this.state.busy = false;
        }
    }

    async reviewAndPost() {
        if (this.state.busy) {
            return;
        }
        if (this.anyDirty && !(await this.save())) {
            return;
        }
        this.state.review = true;
        this.state.postError = "";
    }

    async post() {
        if (this.state.busy || this.state.report) {
            return;
        }
        if (this.cashTotal > 0 && !this.state.confirmCash) {
            this.state.postError = "Confirm that cash was taken from this till.";
            return;
        }
        this.state.busy = true;
        this.state.postError = "";
        try {
            const result = await this.pos.data.call("pos.session", "sfya_expense_post", [
                [this.pos.session.id],
                this.postToken,
                this.state.confirmCash,
            ]);
            this.state.report = result.report_id;
            this.state.review = false;
            this.state.confirmCash = false;
            await this.load();
        } catch (error) {
            this.state.postError = this.errorMessage(
                error,
                "Could not post these expenses. Retry to keep the same posting."
            );
        } finally {
            this.state.busy = false;
        }
    }

    async correct() {
        if (this.state.busy || this.correction.done) return;
        const row = this.props.options.corrections.find((r) => r.id === Number(this.correction.id));
        if (!row || !this.correction.confirmed) return;
        this.state.busy = true;
        this.correction.error = "";
        try {
            await this.pos.data.call("pos.session", "sfya_correct_expense_cash", [
                [this.pos.session.id], row.id, row.total_amount_currency, this.correction.amount, this.correction.reason,
            ]);
            this.correction.done = true;
        } catch (error) {
            this.correction.error = this.errorMessage(error, "Could not confirm correction. Reopen this window to check the current amount.");
        } finally {
            this.state.busy = false;
        }
    }

    async reverse() {
        if (this.state.busy || this.reversal.done) return;
        const row = this.props.options.reversals.find((r) => r.id === Number(this.reversal.id));
        if (!row || !this.reversal.confirmed) return;
        this.state.busy = true;
        this.reversal.error = "";
        try {
            await this.pos.data.call("pos.session", "sfya_reverse_expense_cash", [
                [this.pos.session.id], row.id, row.total_amount_currency, this.reversal.reason,
            ]);
            this.reversal.done = true;
        } catch (error) {
            this.reversal.error = this.errorMessage(error, "Could not confirm reversal. Reopen this window to check.");
        } finally {
            this.state.busy = false;
        }
    }
}

patch(ControlButtons.prototype, {
    setup() {
        super.setup(...arguments);
        this.sfyaExpense = useState({ options: false });
        onWillStart(async () => {
            try {
                this.sfyaExpense.options = await this.pos.data.call("pos.session", "sfya_expense_options", [[this.pos.session.id]]);
            } catch {
                // Expense availability must not block normal POS use.
            }
        });
    },
    async openSfyaExpense() {
        const options = await this.pos.data.call("pos.session", "sfya_expense_options", [[this.pos.session.id]]);
        if (options) this.dialog.add(ExpenseDialog, { options });
    },
});
