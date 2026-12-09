import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { ReceiptScreen } from "@point_of_sale/app/screens/receipt_screen/receipt_screen";

patch(ReceiptScreen.prototype, {
    setup() {
        super.setup();
        this.sfyaWhatsappBusy = false;
    },

    get sfyaWhatsappPartner() {
        const order = this.currentOrder;
        return order ? order.get_partner() : false;
    },

    get sfyaWhatsappPhone() {
        const partner = this.sfyaWhatsappPartner;
        return partner ? partner.mobile || partner.phone || "" : "";
    },

    get sfyaWhatsappVisible() {
        return Boolean(
            this.pos.config?.sfya_whatsapp_receipt_enabled && this.sfyaWhatsappPhone
        );
    },

    sfyaWhatsAppUrl(payload) {
        return `https://wa.me/${payload.phone}?text=${encodeURIComponent(payload.text)}`;
    },

    sfyaBase64ToBlob(base64) {
        const binary = atob(base64);
        const bytes = new Uint8Array(binary.length);
        for (let index = 0; index < binary.length; index++) {
            bytes[index] = binary.charCodeAt(index);
        }
        return new Blob([bytes], { type: "image/png" });
    },

    async sfyaCopyImage(blob) {
        if (!navigator.clipboard || typeof ClipboardItem === "undefined") {
            throw new Error("Clipboard image API is not available");
        }
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    },

    sfyaDownloadImage(blob, filename) {
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename || "receipt.png";
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
    },

    sfyaOpenWhatsApp(url, pendingWindow) {
        if (pendingWindow && !pendingWindow.closed) {
            pendingWindow.location.replace(url);
            pendingWindow.focus();
            return true;
        }
        const opened = window.open(url, "_blank");
        if (opened) {
            return true;
        }
        const link = document.createElement("a");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        document.body.appendChild(link);
        link.click();
        link.remove();
        return true;
    },

    sfyaErrorMessage(error) {
        return (
            error?.data?.message ||
            error?.message ||
            _t("Could not prepare the WhatsApp receipt.")
        );
    },

    async sfyaLog(order, mode, phone) {
        try {
            await this.pos.data.call("pos.order", "sfya_whatsapp_log", [
                [order.id],
                mode,
                phone,
            ]);
        } catch (error) {
            console.error("POS WhatsApp receipt log failed", error);
            this.notification.add(
                _t("The bill was copied, but the action could not be logged."),
                { type: "warning" }
            );
        }
    },

    async sfyaSendOnWhatsApp() {
        const order = this.currentOrder;
        if (!order || this.sfyaWhatsappBusy) {
            return;
        }
        if (typeof order.id !== "number") {
            this.notification.add(
                _t("This order is not synced yet. Sync it and try again."),
                { type: "danger" }
            );
            return;
        }

        // Open the window inside the click handler so browsers allow it. Take
        // focus back immediately: clipboard writes require a focused document.
        const pendingWindow = window.open("", "_blank");
        window.focus();
        this.sfyaWhatsappBusy = true;
        try {
            this.notification.add(_t("Preparing the bill image..."), { type: "info" });
            const payload = await this.pos.data.call("pos.order", "sfya_whatsapp_payload", [
                [order.id],
            ]);
            const blob = this.sfyaBase64ToBlob(payload.image_b64);
            let copied = false;
            try {
                await this.sfyaCopyImage(blob);
                copied = true;
                this.notification.add(
                    _t("Bill copied - press Ctrl+V in WhatsApp, then Send."),
                    { type: "success" }
                );
            } catch (error) {
                console.error("POS WhatsApp clipboard copy failed", error);
                this.notification.add(
                    _t(
                        "Could not copy the bill image to the clipboard. The image was downloaded instead."
                    ),
                    { type: "danger" }
                );
                this.sfyaDownloadImage(blob, payload.filename);
            }

            this.sfyaOpenWhatsApp(this.sfyaWhatsAppUrl(payload), pendingWindow);
            if (copied) {
                await this.sfyaLog(order, "direct", payload.phone);
            }
        } catch (error) {
            if (pendingWindow && !pendingWindow.closed) {
                pendingWindow.close();
            }
            this.notification.add(this.sfyaErrorMessage(error), { type: "danger" });
        } finally {
            this.sfyaWhatsappBusy = false;
        }
    },

    async sfyaCopyBillForGroup() {
        const order = this.currentOrder;
        if (!order || this.sfyaWhatsappBusy) {
            return;
        }
        if (typeof order.id !== "number") {
            this.notification.add(
                _t("This order is not synced yet. Sync it and try again."),
                { type: "danger" }
            );
            return;
        }

        this.sfyaWhatsappBusy = true;
        try {
            this.notification.add(_t("Preparing the bill image..."), { type: "info" });
            const payload = await this.pos.data.call("pos.order", "sfya_whatsapp_payload", [
                [order.id],
            ]);
            const blob = this.sfyaBase64ToBlob(payload.image_b64);
            try {
                await this.sfyaCopyImage(blob);
            } catch (error) {
                console.error("POS WhatsApp clipboard copy failed", error);
                this.notification.add(
                    _t(
                        "Could not copy the bill image to the clipboard. The image was downloaded instead."
                    ),
                    { type: "danger" }
                );
                this.sfyaDownloadImage(blob, payload.filename);
                return;
            }
            this.notification.add(
                _t("Bill copied - paste it in the WhatsApp group"),
                { type: "success" }
            );
            await this.sfyaLog(order, "group", payload.phone);
        } catch (error) {
            this.notification.add(this.sfyaErrorMessage(error), { type: "danger" });
        } finally {
            this.sfyaWhatsappBusy = false;
        }
    },
});
