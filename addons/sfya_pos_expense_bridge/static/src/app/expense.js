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
    }

    get isCash() {
        return Number(this.state.journal) === this.props.options.cash_id;
    }

    async submit() {
        if (this.state.busy || this.state.report) return;
        this.state.busy = true;
        this.state.error = "";
        try {
            const result = await this.pos.data.call("pos.session", "sfya_record_expense", [
                [this.pos.session.id], { token: this.token, product_id: this.state.product,
                    journal_id: this.state.journal, amount: this.state.amount,
                    description: this.state.description, bank_reference: this.state.reference,
                    cash_confirmed: this.state.confirmed },
            ]);
            this.state.report = result.report_id;
        } catch (error) {
            this.state.error = error?.data?.message || "Could not confirm submission. Retry in this window to avoid a duplicate.";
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
    openSfyaExpense() {
        this.dialog.add(ExpenseDialog, { options: this.sfyaExpense.options });
    },
});
