/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

export class BulkCollectModal extends Component {
    static template = "sfya_pos_cash_movement.BulkCollectModal";
    static components = { Dialog };
    static props = { close: Function };

    setup() {
        this.pos = useService("pos");
        this.state = useState({ rows: [], journals: [], search: "", review: null,
            tags: [], tagId: null, matchingIds: null,
            result: null, busy: false, error: "", acknowledged: false, uncertain: false });
        onWillStart(() => this.run(async () => {
            const [rows, journals, tags] = await Promise.all([
                this.pos.data.call("res.partner", "get_customer_balances", []),
                this.pos.data.call("pos.session", "get_sfya_allowed_journals", [this.pos.session.id]),
                this.pos.data.call("res.partner", "get_customer_overview_tags", []),
            ]);
            this.state.rows = rows.map((row) => ({ ...row, amount: "", journal: "" }));
            this.state.journals = journals;
            this.state.tags = tags;
        }));
    }

    async run(action, posting = false) {
        if (this.state.busy) return;
        this.state.busy = true;
        this.state.error = "";
        try {
            await action();
        } catch (error) {
            this.state.error = error?.data?.message || _t("Could not complete the request. Please try again.");
            if (posting && !error?.data?.message) this.state.uncertain = true;
        } finally {
            this.state.busy = false;
        }
    }

    get visibleRows() {
        const search = this.state.search.trim().toLowerCase();
        const ids = this.state.matchingIds;
        return this.state.rows.filter((row) =>
            (!ids || ids.has(row.partner_id)) && row.partner_name.toLowerCase().includes(search));
    }

    async changeTag(event) {
        const select = event.target;
        const tagId = select.value ? Number(select.value) : null;
        await this.run(async () => {
            const rows = tagId ? await this.pos.data.call("res.partner", "get_customer_balances", [], {
                tag_id: tagId,
            }) : null;
            this.state.matchingIds = rows ? new Set(rows.map((row) => row.partner_id)) : null;
            this.state.tagId = tagId;
        });
        select.value = this.state.tagId ?? "";
    }

    get entries() {
        return this.state.rows.filter((row) => row.amount !== "").map((row) => ({
            partner_id: row.partner_id, amount: Number(row.amount), journal_id: Number(row.journal),
        }));
    }

    get hasDuplicates() {
        return this.state.review.rows.some((row) => row.duplicate);
    }

    get totals() {
        const totals = new Map();
        for (const row of this.state.review.rows) {
            const total = totals.get(row.journal_id) || { ...row, amount: 0 };
            total.amount += row.amount;
            totals.set(row.journal_id, total);
        }
        return [...totals.values()];
    }

    format(amount, currency = "PKR") {
        return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
    }

    review() {
        return this.run(async () => {
            this.state.review = await this.pos.data.call("account.payment", "sfya_pos_review_bulk",
                [this.pos.session.id, this.entries]);
            this.state.acknowledged = false;
        });
    }

    back() {
        this.state.review = null;
        this.state.error = "";
    }

    post() {
        return this.run(async () => {
            this.state.result = await this.pos.data.call("account.payment", "sfya_pos_post_bulk",
                [this.pos.session.id, this.state.review.token, this.state.acknowledged]);
        }, true);
    }
}
