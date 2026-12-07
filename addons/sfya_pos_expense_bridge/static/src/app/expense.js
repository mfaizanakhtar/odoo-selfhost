/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { ControlButtons } from "@point_of_sale/app/screens/product_screen/control_buttons/control_buttons";

class ExpenseDialog extends Component {
    static template = "sfya_pos_expense_bridge.ExpenseDialog";
    static components = { Dialog };
    static props = ["options", "close"];

    setup() {
        this.pos = useService("pos");
        this.token = crypto.randomUUID();
        this.state = useState({ journal: String(this.props.options.cash_id), product: "", amount: "",
            description: "", reference: "", confirmed: false, busy: false, error: "", report: false });
        this.correction = useState({ id: "", amount: "", reason: "", confirmed: false, error: "", done: false });
        this.reversal = useState({ id: "", reason: "", confirmed: false, error: "", done: false });
    }

    get isCash() {
        return Number(this.state.journal) === this.props.options.cash_id;
    }

    async submit() {
        if (this.state.busy || this.state.report) return;
        this.state.busy = true;
        this.state.error = "";
        try {
            const file = this.receipt;
            if (file?.size > 5 * 1024 * 1024) {
                this.state.error = "Choose a receipt up to 5 MB.";
                return;
            }
            const receipt = file && await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onerror = reject;
                reader.onload = () => resolve({ name: file.name, data: reader.result.split(",", 2)[1] });
                reader.readAsDataURL(file);
            });
            const result = await this.pos.data.call("pos.session", "sfya_record_expense", [
                [this.pos.session.id], { token: this.token, product_id: this.state.product,
                    journal_id: this.state.journal, amount: this.state.amount,
                    description: this.state.description, bank_reference: this.state.reference,
                    cash_confirmed: this.state.confirmed, receipt },
            ]);
            this.state.report = result.report_id;
        } catch (error) {
            this.state.error = error?.data?.message || "Could not confirm submission. Retry in this window to avoid a duplicate.";
        } finally {
            this.state.busy = false;
        }
    }

    selectReceipt(event) {
        this.receipt = event.target.files[0];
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
            this.correction.error = error?.data?.message || "Could not confirm correction. Reopen this window to check the current amount.";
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
            this.reversal.error = error?.data?.message || "Could not confirm reversal. Reopen this window to check.";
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
