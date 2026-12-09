import { patch } from "@web/core/utils/patch";
import { formatCurrency } from "@point_of_sale/app/models/utils/currency";
import { PosOrder } from "@point_of_sale/app/models/pos_order";
import { OrderReceipt } from "@point_of_sale/app/screens/receipt_screen/receipt/order_receipt";

/**
 * Layouts supported by this addon.
 * Keep in sync with `sfya_receipt_layout` on pos.config and with the
 * layout branches in static/src/app/order_receipt.xml.
 */
export const SFYA_RECEIPT_LAYOUTS = ["classic", "formal1", "formal3", "formal4"];

/**
 * Default used whenever the register setting is empty or unknown, so a bad
 * value can never break printing.
 */
export const SFYA_DEFAULT_RECEIPT_LAYOUT = "formal4";

export function normalizeReceiptLayout(value) {
    return SFYA_RECEIPT_LAYOUTS.includes(value)
        ? value
        : SFYA_DEFAULT_RECEIPT_LAYOUT;
}

patch(OrderReceipt.prototype, {
    /**
     * Layout used by the current render. Reads the value exported with the
     * printing payload (computed at print time from the register setting) and
     * falls back to formal4 for empty/unknown values.
     */
    get sfyaReceiptLayout() {
        return normalizeReceiptLayout(this.props.data?.receiptLayout);
    },
});

patch(PosOrder.prototype, {
    /**
     * Cashier name with employee fallback.
     * Upstream returns this.user_id?.name only.
     * We try employee_id first (when "Use Employees in POS" is enabled)
     * then fall back to user_id, then empty string.
     */
    getCashierName() {
        return this.employee_id?.name || this.user_id?.name || "";
    },

    /**
     * Extend printing payload with SFYA-specific fields.
     * Preserves all upstream fields; only adds new ones.
     */
    export_for_printing(baseUrl, headerData) {
        const data = super.export_for_printing(baseUrl, headerData);

        const stripTrailingZeros = (s) =>
            typeof s === "string" ? s.replace(/\.00(?!\d)/g, "") : s;
        const stripCurrency = (s) =>
            typeof s === "string"
                ? s.replace(/\s*Rs\.?\s*/gi, "").trim()
                : s;
        const sortedLines = this.getSortedOrderlines();
        const cleanedOrderlines = (data.orderlines || []).map((l, index) => {
            const line = sortedLines[index];
            const grossUnit = line ? line.getUnitDisplayPriceBeforeDiscount() : null;
            const grossAmount = line ? grossUnit * line.qty : null;
            return {
                ...l,
                qty: stripTrailingZeros(l.qty),
                unitPrice: stripCurrency(stripTrailingZeros(l.unitPrice)),
                price: stripCurrency(stripTrailingZeros(l.price)),
                // RATE and AMOUNT are shown before the discount so the printed
                // Subtotal - Discount always equals the Invoice Total.
                grossUnitPrice:
                    grossUnit === null
                        ? stripCurrency(stripTrailingZeros(l.unitPrice))
                        : formatCurrency(grossUnit, this.currency),
                grossPrice:
                    grossAmount === null
                        ? stripCurrency(stripTrailingZeros(l.price))
                        : formatCurrency(grossAmount, this.currency),
            };
        });

        const total = this.get_total_with_tax();
        const payments = this.payment_ids || [];
        const isCredit = (p) => p.payment_method_id?.type === "pay_later";
        const paymentReceived = payments
            .filter((p) => !isCredit(p))
            .reduce((s, p) => s + (p.amount || 0), 0);
        const onCredit = payments
            .filter(isCredit)
            .reduce((s, p) => s + (p.amount || 0), 0);
        const prevBalanceRaw = this.prev_balance_cached ?? 0;
        const prevDue = Math.max(0, prevBalanceRaw);
        const advance = Math.max(0, -prevBalanceRaw);
        const balanceDue = Math.max(0, prevBalanceRaw + onCredit);
        const changeDue = Math.max(0, paymentReceived + onCredit - total);
        const grandTotalWithPrev = total + prevBalanceRaw; // signed; negative = customer credit

        const paymentSummary = [
            ...new Set(
                payments
                    .filter((p) => !p.is_change)
                    .map((p) => p.payment_method_id?.name)
                    .filter(Boolean)
            ),
        ].join(", ");

        let dateOnly = "";
        let timeOnly = "";
        if (this.date_order) {
            const d = new Date(this.date_order.replace(" ", "T") + "Z");
            const dd = String(d.getDate()).padStart(2, "0");
            const mm = String(d.getMonth() + 1).padStart(2, "0");
            const yyyy = d.getFullYear();
            dateOnly = `${dd}/${mm}/${yyyy}`;

            let h = d.getHours();
            const m = String(d.getMinutes()).padStart(2, "0");
            const ampm = h >= 12 ? "PM" : "AM";
            h = h % 12 || 12;
            timeOnly = `${String(h).padStart(2, "0")}:${m} ${ampm}`;
        }

        const totalQty = (this.lines || []).reduce(
            (sum, l) => sum + (l.qty || 0),
            0
        );

        const totalDiscount = (this.lines || []).reduce(
            (sum, l) => sum + ((l.qty || 0) * (l.price_unit || 0) * ((l.discount || 0) / 100)),
            0
        );

        return {
            ...data,
            orderlines: cleanedOrderlines,
            partnerName: this.partner_id?.name || "",
            dateOnly,
            timeOnly,
            totalQty,
            total_discount: totalDiscount,
            subtotalGross: (data.total_without_tax || 0) + (data.total_discount || 0),
            paymentReceived,
            onCredit,
            prevDue,
            advance,
            balanceDue,
            changeDue,
            grandTotalWithPrev,
            invoiceNo: (this.pos_reference || "").replace(/^Order\s+/, "").trim(),
            paymentSummary,
            // Layout is resolved at print time, so reprints always use the
            // layout currently selected on the register.
            receiptLayout: normalizeReceiptLayout(this.config?.sfya_receipt_layout),
        };
    },
});
