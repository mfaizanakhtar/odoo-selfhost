"""Server-side PNG rendering for the POS WhatsApp receipt.

The receipt is intentionally drawn from the order data instead of the POS
browser DOM.  That keeps the image identical on every register and lets the
image be generated through a normal Odoo RPC call.
"""

import io
import os

from PIL import Image, ImageDraw, ImageFont

WIDTH = 720
PADDING = 40
CONTENT_WIDTH = WIDTH - (2 * PADDING)

INK = '#111827'
MUTED = '#4b5563'
RULE = '#d1d5db'
BACKGROUND = '#ffffff'

FONT_REGULAR_CANDIDATES = (
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
    '/usr/share/fonts/truetype/freefont/FreeSans.ttf',
)
FONT_BOLD_CANDIDATES = (
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    '/usr/share/fonts/truetype/freefont/FreeSansBold.ttf',
)


def _load_font(size, bold=False):
    candidates = FONT_BOLD_CANDIDATES if bold else FONT_REGULAR_CANDIDATES
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 9.2
        return ImageFont.load_default()


def _line_height(font):
    size = getattr(font, 'size', 12)
    return max(1, int(round(size * 1.35)))


def _text_width(draw, text, font):
    return draw.textlength(text, font=font)


def _wrap(draw, text, font, max_width):
    """Wrap text on word boundaries, keeping words longer than the line."""
    words = str(text or '').split()
    if not words:
        return ['']
    lines = []
    current = words[0]
    for word in words[1:]:
        candidate = current + ' ' + word
        if _text_width(draw, candidate, font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _money(order, amount):
    try:
        return order.currency_id.format(amount)
    except Exception:
        return '{:,.2f}'.format(amount)


def _qty(qty):
    return '{:g}'.format(qty or 0.0)


class _ReceiptBuilder:
    def __init__(self, order, reference, draw):
        self.order = order
        self.reference = reference
        self.draw = draw
        self.blocks = []

    def space(self, height):
        self.blocks.append(('space', {'height': height}))

    def divider(self, gap_before=12, gap_after=12):
        self.blocks.append(('divider', {'before': gap_before, 'after': gap_after}))

    def text(self, text, font, align='left', color=INK, gap=5):
        lines = _wrap(self.draw, text, font, CONTENT_WIDTH)
        self.blocks.append(('text', {
            'lines': lines,
            'font': font,
            'align': align,
            'color': color,
            'gap': gap,
        }))

    def kv(self, label, value, font, color=INK, gap=4):
        self.blocks.append(('kv', {
            'label': str(label),
            'value': str(value),
            'font': font,
            'color': color,
            'gap': gap,
        }))

    def item(self, quantity, name, amount, font):
        text = '{} x {}'.format(quantity, name)
        lines = _wrap(self.draw, text, font, CONTENT_WIDTH - 170)
        self.blocks.append(('item', {
            'lines': lines,
            'amount': amount,
            'font': font,
            'gap': 8,
        }))

    def height(self):
        total = PADDING
        for kind, data in self.blocks:
            if kind == 'space':
                total += data['height']
            elif kind == 'divider':
                total += data['before'] + 1 + data['after']
            elif kind == 'text':
                total += len(data['lines']) * _line_height(data['font']) + data['gap']
            elif kind == 'kv':
                total += _line_height(data['font']) + data['gap']
            elif kind == 'item':
                total += len(data['lines']) * _line_height(data['font']) + data['gap']
        return max(total + PADDING, 320)

    def render(self, image):
        draw = ImageDraw.Draw(image)
        y = PADDING
        for kind, data in self.blocks:
            if kind == 'space':
                y += data['height']
            elif kind == 'divider':
                y += data['before']
                draw.line((PADDING, y, WIDTH - PADDING, y), fill=RULE, width=1)
                y += 1 + data['after']
            elif kind == 'text':
                font = data['font']
                for line in data['lines']:
                    width = _text_width(draw, line, font)
                    if data['align'] == 'center':
                        x = (WIDTH - width) / 2
                    elif data['align'] == 'right':
                        x = WIDTH - PADDING - width
                    else:
                        x = PADDING
                    draw.text((x, y), line, font=font, fill=data['color'])
                    y += _line_height(font)
                y += data['gap']
            elif kind == 'kv':
                font = data['font']
                line_y = y
                draw.text((PADDING, line_y), data['label'], font=font, fill=data['color'])
                value_width = _text_width(draw, data['value'], font)
                draw.text(
                    (WIDTH - PADDING - value_width, line_y),
                    data['value'],
                    font=font,
                    fill=data['color'],
                )
                y += _line_height(font) + data['gap']
            elif kind == 'item':
                font = data['font']
                first_line_y = y
                for line in data['lines']:
                    draw.text((PADDING, y), line, font=font, fill=INK)
                    y += _line_height(font)
                amount_width = _text_width(draw, data['amount'], font)
                draw.text(
                    (WIDTH - PADDING - amount_width, first_line_y),
                    data['amount'],
                    font=font,
                    fill=INK,
                )
                y += data['gap']
        return image


def _company_address_lines(company):
    partner = company.partner_id
    lines = []
    if partner.street:
        lines.append(partner.street)
    if partner.street2:
        lines.append(partner.street2)
    city_line = ' '.join(part for part in (partner.zip, partner.city) if part)
    if city_line:
        lines.append(city_line)
    if partner.country_id:
        lines.append(partner.country_id.name)
    if partner.phone or company.phone:
        lines.append(partner.phone or company.phone)
    return lines


def render_receipt_png(order, reference):
    """Return a PNG receipt image as bytes for the given POS order."""
    dummy = Image.new('RGB', (WIDTH, 10), BACKGROUND)
    builder = _ReceiptBuilder(order, reference, ImageDraw.Draw(dummy))

    title_font = _load_font(30, bold=True)
    heading_font = _load_font(24, bold=True)
    body_font = _load_font(20)
    small_font = _load_font(17)
    total_font = _load_font(25, bold=True)
    footer_font = _load_font(19)

    company = order.company_id
    partner = order.partner_id

    builder.space(4)
    builder.text(company.name or '', title_font, align='center', gap=3)
    for line in _company_address_lines(company):
        builder.text(line, small_font, align='center', color=MUTED, gap=2)
    builder.space(8)
    builder.divider(gap_before=2, gap_after=10)

    builder.text('RECEIPT', heading_font, align='center', gap=10)
    order_reference = order.pos_reference or (
        order.name if order.name and order.name != '/' else reference
    )
    builder.kv('Order', order_reference, body_font)
    if order.account_move and order.account_move.name != order_reference:
        builder.kv('Invoice', order.account_move.name, body_font)
    if order.date_order:
        builder.kv('Date', order.sfya_whatsapp_local_date(), body_font)
    if partner:
        builder.kv('Customer', partner.name or 'Customer', body_font)

    builder.divider()

    for line in order.lines:
        name = line.full_product_name or line.product_id.display_name or line.name or ''
        builder.item(_qty(line.qty), name, _money(order, line.price_subtotal_incl), body_font)

    builder.divider()

    total = order.amount_total or 0.0
    tax = order.amount_tax or 0.0
    discount = sum(
        (line.price_unit or 0.0) * (line.qty or 0.0) * (line.discount or 0.0) / 100.0
        for line in order.lines
    )
    subtotal = total - tax + discount

    builder.kv('Subtotal', _money(order, subtotal), body_font)
    if abs(discount) > 0.005:
        builder.kv('Discount', '- ' + _money(order, abs(discount)), body_font)
    builder.kv('Tax', _money(order, tax), body_font)
    builder.kv('TOTAL', _money(order, total), total_font, gap=6)

    payments = order.payment_ids.filtered(lambda payment: not payment.is_change)
    if payments:
        builder.divider()
        for payment in payments:
            label = payment.payment_method_id.name or 'Payment'
            builder.kv(label, _money(order, payment.amount), body_font)

    recorded_change = sum(
        -payment.amount for payment in order.payment_ids if payment.is_change
    )
    change = recorded_change if recorded_change > 0.005 else (
        (order.amount_paid or 0.0) - total
    )
    if change > 0.005:
        builder.kv('Change', _money(order, change), body_font)

    builder.space(18)
    builder.text('Thank you', footer_font, align='center', color=MUTED, gap=0)

    height = builder.height()
    image = Image.new('RGB', (WIDTH, height), BACKGROUND)
    builder.render(image)

    output = io.BytesIO()
    image.save(output, format='PNG', optimize=True)
    return output.getvalue()
