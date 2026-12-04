/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ControlButtons } from "@point_of_sale/app/screens/product_screen/control_buttons/control_buttons";
import { CashMovementModal } from "./cash_movement_modal";
import { CustomerOverviewModal } from "./customer_overview_modal";
import { BulkCollectModal } from "./bulk_collect_modal";

patch(ControlButtons.prototype, {
    openCollect() {
        this.dialog.add(CashMovementModal, { mode: "collect" });
    },
    openPayout() {
        this.dialog.add(CashMovementModal, { mode: "payout" });
    },
    openBulkCollect() {
        this.dialog.add(BulkCollectModal, {});
    },
    openDrawing() {
        this.dialog.add(CashMovementModal, { mode: "drawing" });
    },
    openTransfer() {
        this.dialog.add(CashMovementModal, { mode: "transfer" });
    },
    openSalaryAdvance() {
        this.dialog.add(CashMovementModal, { mode: "salary_advance" });
    },
    openSalaryPayment() {
        this.dialog.add(CashMovementModal, { mode: "salary_payment" });
    },
    openOverview() {
        this.dialog.add(CustomerOverviewModal, {});
    },
});
