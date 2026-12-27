"""
Customer emails for website orders, sent with Amazon SES (the gladpharmacy.com domain is verified).

Order received: sent once, when the PayPal payment is authorised (POST .../authorize). The money is
only held at that point, and staff may still void it, so the email says the order is *received*,
not confirmed, and that another email follows once it is (captured and sent, or ready to collect).
Order confirmed: sent once, when staff take the payment (POST /orders/{order_id}/capture).
Order cancelled: sent once, when staff release it (POST /orders/{order_id}/void).

The HTML is rendered here, not stored as an SES template, because the item list varies. It uses
tables and inline styles so it holds up in Outlook and Gmail, and comes with a plain-text part.

Settings (env prefix shop_email_):
  SHOP_EMAIL_SENDER     From address. Default "Glad Pharmacy <orders@gladpharmacy.com>".
  SHOP_EMAIL_REPLY_TO   Optional Reply-To, e.g. a monitored shop inbox.
  SHOP_EMAIL_REGION     SES region. Default eu-west-2, where the domain is verified.
  SHOP_EMAIL_ENABLED    false to skip sending (the order still goes through).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from logging import getLogger
from typing import Callable, Optional

import boto3
import pytz
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.models import Branch, DeliveryService, Fulfilment, OrderEvents, OrderItems, Orders, QuestionnaireStatus
from routers.website.checkout.delivery import LABELS as DELIVERY_LABELS
from shop_charges import charge_for

logger = getLogger("fastapi")

LONDON = pytz.timezone("Europe/London")
SITE_URL = "https://gladpharmacy.co.uk"

# Brand colours (glad-website/src/index.css).
NAVY = "#163d63"
INK = "#10263b"
INK_SOFT = "#4a5d70"
BLUE = "#2b6aa6"
GREEN = "#2e7d32"
LOGO_GREEN = "#5cb85c"
MINT = "#eaf6ea"
SKY = "#eef4fa"
RULE = "#d9e2ec"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"


@dataclass(frozen=True)
class BranchInfo:
    name: str
    street: str
    town: str
    postcode: str
    phone: str
    phone_href: str
    hours: str


BRANCHES = {
    Branch.LOWDHAM.value: BranchInfo(
        "Lowdham Pharmacy", "49 Main Street", "Lowdham, Nottingham", "NG14 7AB",
        "0115 966 3228", "tel:+441159663228", "Mon–Fri 9am–6pm, Sat 9am–1pm",
    ),
    Branch.CALVERTON.value: BranchInfo(
        "Glad Pharmacy Calverton", "3–5 St. Wilfrids Square", "Calverton, Nottingham", "NG14 6FP",
        "0115 965 2377", "tel:+441159652377", "Mon–Fri 9am–6pm, Sat 9am–1pm",
    ),
}


class OrderEmailSettings(BaseSettings):

    class Config:
        env_prefix = "shop_email_"
        case_sensitive = False

    sender: str = "Glad Pharmacy <orders@gladpharmacy.com>"
    reply_to: Optional[str] = None
    region: str = "eu-west-2"
    enabled: bool = True


@dataclass(frozen=True)
class Email:
    subject: str
    html: str
    text: str


def _money(value: Decimal) -> str:
    return f"£{value:,.2f}"


def _e(value: Optional[str]) -> str:
    return escape(value or "", quote=True)


def _value(enum_or_str) -> Optional[str]:
    return getattr(enum_or_str, "value", enum_or_str)


def _address_lines(name, line_1, line_2, town, city, postcode) -> list[str]:
    return [part for part in (name, line_1, line_2, town, city, postcode) if part]


def _vat_included(order: Orders, items: Optional[list[OrderItems]] = None) -> Decimal:
    """
    VAT inside the item prices, after any coupon (prices include VAT at each product's rate, and a coupon takes the
    same share off each). `items`: all of them by default.
    """
    total = Decimal("0")
    for item in order.items if items is None else items:
        line = item.unit_price * item.quantity
        rate = item.vat_rate or Decimal("0")
        if rate:
            total += line * rate / (100 + rate)
    if order.discount and order.subtotal:
        total *= 1 - order.discount / order.subtotal
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------- Shared layout ----------


def _td(content: str, style: str = "") -> str:
    return f'<td style="font-family:{FONT};{style}">{content}</td>'


def _item_rows(order: Orders, items: Optional[list[OrderItems]] = None) -> str:
    return "".join(
        f"""<tr>
  {_td(f'{_e(item.product.name if item.product else f"Product {item.item_id}")}<br><span style="color:{INK_SOFT};font-size:14px;">{item.quantity} × {_money(item.unit_price)}</span>', f'padding:12px 0;border-bottom:1px solid {RULE};font-size:16px;line-height:1.4;color:{INK};')}
  {_td(_money(item.unit_price * item.quantity), f'padding:12px 0 12px 16px;border-bottom:1px solid {RULE};font-size:16px;font-weight:700;color:{INK};text-align:right;white-space:nowrap;vertical-align:top;')}
</tr>"""
        for item in (order.items if items is None else items)
    )


def _sum_row(label: str, value: str, strong: bool = False) -> str:
    size = "20px" if strong else "16px"
    weight = "700" if strong else "400"
    pad = "14px 0 4px" if strong else "6px 0"
    return f"""<tr>
  {_td(_e(label), f'padding:{pad};font-size:{size};font-weight:{weight};color:{INK};')}
  {_td(value, f'padding:{pad};font-size:{size};font-weight:700;color:{INK};text-align:right;white-space:nowrap;')}
</tr>"""


def _block(heading: str, lines: list[str], note: str = "") -> str:
    body = "<br>".join(_e(line) for line in lines)
    if note:
        body += f'<br><span style="color:{INK_SOFT};font-size:14px;">{_e(note)}</span>'
    return f"""<p style="margin:0 0 6px;font-family:{FONT};font-size:13px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:{INK_SOFT};">{_e(heading)}</p>
<p style="margin:0;font-family:{FONT};font-size:15px;line-height:1.55;color:{INK};">{body}</p>"""


def _card_top(label: str, heading: str, color: str) -> str:
    return f"""<p style="margin:0 0 8px;font-family:{FONT};font-size:15px;font-weight:700;color:{color};">{_e(label)}</p>
  <h1 style="margin:0 0 12px;font-family:Georgia, 'Times New Roman', serif;font-size:28px;line-height:1.2;font-weight:700;color:{NAVY};">{_e(heading)}</h1>"""


def _card_heading(text: str) -> str:
    return f"""<h2 style="margin:32px 0 4px;font-family:Georgia, 'Times New Roman', serif;font-size:20px;color:{NAVY};">{_e(text)}</h2>"""


def _mint_note(strong: str, rest: str) -> str:
    content = f'<strong style="color:{INK};">{_e(strong)}</strong> {_e(rest)}'
    return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{MINT};border-radius:12px;">
  <tr>{_td(content, f'padding:14px 18px;font-size:15px;line-height:1.55;color:{INK};')}</tr>
  </table>"""


def _page(order: Orders, subject: str, preheader: str, card: str) -> str:
    """The whole email around its white card: the logo, how to get help, and who we are."""
    help_phones = " or ".join(
        f'<a href="{b.phone_href}" style="color:{BLUE};font-weight:700;text-decoration:none;">{_e(b.phone)}</a> ({_e(b.name.replace("Glad Pharmacy ", ""))})'
        for b in BRANCHES.values()
    )

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{_e(subject)}</title>
</head>
<body style="margin:0;padding:0;background:{SKY};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">{_e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{SKY};">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;">

<tr><td style="padding:4px 8px 20px;">
  <a href="{SITE_URL}" style="text-decoration:none;font-family:{FONT};font-size:26px;font-weight:800;letter-spacing:-0.01em;"><span style="color:{BLUE};">Glad</span><span style="color:{LOGO_GREEN};">Pharmacy</span></a>
</td></tr>

<tr><td style="background:#ffffff;border-radius:16px;padding:32px 28px;">
{card}</td></tr>

<tr><td style="padding:24px 8px 0;font-family:{FONT};font-size:15px;line-height:1.6;color:{INK};">
  <strong>Questions about your order?</strong> Call us on {help_phones} and quote order number {order.id}.
</td></tr>

<tr><td style="padding:24px 8px 8px;font-family:{FONT};font-size:12px;line-height:1.6;color:{INK_SOFT};">
  Glad Pharmacy, G.M. Lad Ltd · Lowdham Pharmacy (GPhC 1035688) and Glad Pharmacy Calverton (GPhC 1089938) · <a href="{SITE_URL}" style="color:{INK_SOFT};">gladpharmacy.co.uk</a><br>
  You're getting this email because an order was placed with this address on our website.
</td></tr>

</table>
</td></tr>
</table>
</body>
</html>"""


def _items_text(order: Orders, items: Optional[list[OrderItems]] = None) -> str:
    return "\n".join(
        f"  {item.quantity} x {item.product.name if item.product else f'Product {item.item_id}'}  {_money(item.unit_price * item.quantity)}"
        for item in (order.items if items is None else items)
    )


def _text_footer(order: Orders) -> str:
    return f"""Questions about your order? Call us on {" or ".join(f"{b.phone} ({b.name.replace('Glad Pharmacy ', '')})" for b in BRANCHES.values())} and quote order number {order.id}.

Glad Pharmacy, G.M. Lad Ltd
{SITE_URL}
"""


def _list_words(words: list[str]) -> str:
    """'a', 'a and b', 'a, b and c'."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _first_name(order: Orders) -> str:
    return (order.name or "").split()[0] if order.name else "there"


# ---------- Order received ----------


def order_received_email(order: Orders) -> Email:
    """The 'we've got your order' email. order.items must be loaded with their products."""

    first_name = _first_name(order)
    placed = (order.created.replace(tzinfo=pytz.utc) if order.created.tzinfo is None else order.created).astimezone(LONDON)
    placed_text = f"{placed.day} {placed:%B %Y}, {placed.hour % 12 or 12}:{placed:%M}{'am' if placed.hour < 12 else 'pm'}"
    delivery = _value(order.fulfilment) == Fulfilment.DELIVERY.value
    service = _value(order.delivery_service)
    branch = BRANCHES.get(_value(order.branch), BRANCHES[Branch.LOWDHAM.value])
    vat = _vat_included(order)
    discount_text = f"  Discount  -{_money(order.discount)}\n" if order.discount else ""

    if delivery:
        service_label = DELIVERY_LABELS[DeliveryService(service)][0] if service else "Delivery"
        service_note = DELIVERY_LABELS[DeliveryService(service)][1] if service else ""
        ready_text = "on its way" if service != DeliveryService.LOCAL.value else "out for delivery"
        where_heading = "Delivering to"
        where_lines = _address_lines(order.shipping_name or order.name, order.address_line_1, order.address_line_2, order.town, order.city, order.postcode)
        delivery_row = (service_label, "Free" if not order.delivery_charge else _money(order.delivery_charge))
    else:
        service_label = f"Collect from {branch.name}"
        service_note = f"Open {branch.hours}. We'll email you when it's ready, so please wait for that before coming in."
        ready_text = "ready to collect"
        where_heading = "Collecting from"
        where_lines = [branch.name, branch.street, branch.town, branch.postcode]
        delivery_row = ("Collection", "Free")

    billing_lines = _address_lines(
        order.billing_name, order.billing_address_line_1, order.billing_address_line_2,
        order.billing_town, order.billing_city, order.billing_postcode,
    )

    check_text = (
        "Our pharmacist reviews your order, as it includes a pharmacy medicine, and we make sure everything's in stock."
        if order.requires_approval
        else "We make sure everything's in stock and pack your order."
    )
    steps = [
        ("Order received", "That's this email. You haven't been charged yet.", True),
        ("We check it", check_text, False),
        (
            "Confirmed",
            f"We email you when your order is {ready_text}. That's when we take the payment.",
            False,
        ),
    ]

    subject = f"We've received your order {order.id}"
    preheader = f"Order {order.id}: we'll email you again once it's confirmed. You haven't been charged yet."

    # ----- HTML -----
    step_rows = "".join(
        f"""<tr>
  <td width="40" valign="top" style="padding:0 0 18px;">
    <div style="width:28px;height:28px;border-radius:14px;background:{GREEN if done else '#ffffff'};border:2px solid {GREEN if done else RULE};color:{'#ffffff' if done else INK_SOFT};font-family:{FONT};font-size:14px;font-weight:700;line-height:28px;text-align:center;">{'&#10003;' if done else n}</div>
  </td>
  {_td(f'<strong style="font-size:16px;color:{INK};">{_e(title)}</strong><br><span style="font-size:15px;line-height:1.5;color:{INK_SOFT};">{_e(body)}</span>', 'padding:3px 0 18px 4px;')}
</tr>"""
        for n, (title, body, done) in enumerate(steps, start=1)
    )

    card = f"""  <p style="margin:0 0 8px;font-family:{FONT};font-size:15px;font-weight:700;color:{GREEN};">Order {order.id} received</p>
  <h1 style="margin:0 0 12px;font-family:Georgia, 'Times New Roman', serif;font-size:28px;line-height:1.2;font-weight:700;color:{NAVY};">Thanks, {_e(first_name)}. We've got your order.</h1>
  <p style="margin:0 0 24px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK};">Your order isn't confirmed yet. We'll check it over and email you again when it's {ready_text}.</p>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{SKY};border-radius:12px;">
  <tr><td style="padding:16px 18px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
    <tr>
      {_td(f'<span style="font-size:13px;color:{INK_SOFT};">Order number</span><br><strong style="font-size:20px;color:{NAVY};">{order.id}</strong>', 'padding-right:12px;')}
      {_td(f'<span style="font-size:13px;color:{INK_SOFT};">Placed</span><br><span style="font-size:15px;color:{INK};">{_e(placed_text)}</span>', 'text-align:right;')}
    </tr>
    </table>
  </td></tr>
  </table>

  <h2 style="margin:28px 0 14px;font-family:Georgia, 'Times New Roman', serif;font-size:20px;color:{NAVY};">What happens next</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{step_rows}</table>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{MINT};border-radius:12px;">
  <tr>{_td(f'<strong style="color:{INK};">PayPal is holding {_money(order.total)} for this order.</strong> We only take it once your order is confirmed. If we can\'t supply your order, we release the hold and you won\'t be charged.', f'padding:14px 18px;font-size:15px;line-height:1.55;color:{INK};')}</tr>
  </table>

  <h2 style="margin:32px 0 4px;font-family:Georgia, 'Times New Roman', serif;font-size:20px;color:{NAVY};">Order summary</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
  {_item_rows(order)}
  {_sum_row("Subtotal", _money(order.subtotal))}
  {_sum_row("Discount", f"-{_money(order.discount)}") if order.discount else ""}
  {_sum_row(delivery_row[0], delivery_row[1])}
  {_sum_row("Total", _money(order.total), strong=True)}
  <tr><td colspan="2" style="font-family:{FONT};padding:4px 0 0;font-size:13px;line-height:1.5;color:{INK_SOFT};">Prices include VAT{f" (VAT of {_money(vat)} in the item prices)" if vat else ""}. Paid by PayPal once your order is confirmed.</td></tr>
  </table>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:28px;border-top:1px solid {RULE};">
  <tr><td style="padding:20px 0 0;">{_block(where_heading, where_lines, service_label + (". " + service_note if service_note else "") if delivery else service_note)}</td></tr>
  <tr><td style="padding:20px 0 0;">{_block("Billing address", billing_lines)}</td></tr>
  </table>
"""
    html = _page(order, subject, preheader, card)

    # ----- Plain text -----
    text = f"""Thanks, {first_name}. We've got your order.

Order number: {order.id}
Placed: {placed_text}

Your order isn't confirmed yet. We'll check it over and email you again when it's {ready_text}.

WHAT HAPPENS NEXT
1. Order received: that's this email. You haven't been charged yet.
2. We check it: {check_text}
3. Confirmed: we email you when your order is {ready_text}. That's when we take the payment.

PayPal is holding {_money(order.total)} for this order. We only take it once your order is confirmed. If we can't supply your order, we release the hold and you won't be charged.

ORDER SUMMARY
{_items_text(order)}
  Subtotal  {_money(order.subtotal)}
{discount_text}  {delivery_row[0]}  {delivery_row[1]}
  Total  {_money(order.total)}
Prices include VAT{f" (VAT of {_money(vat)} in the item prices)" if vat else ""}.

{where_heading.upper()}
{chr(10).join(where_lines)}
{service_label if delivery else ""}{(". " + service_note) if delivery and service_note else service_note if not delivery else ""}

BILLING ADDRESS
{chr(10).join(billing_lines)}

{_text_footer(order)}"""
    return Email(subject=subject, html=html, text=text)


# ---------- Order confirmed ----------


TRACKING_URL = "https://www.royalmail.com/track-your-item#/tracking-results/{}"

CONFIRMED, SENT, READY = "confirmed", "sent", "ready"


def order_confirmed_email(order: Orders) -> Email:
    """Sent when staff take the payment: we're packing it, and another email follows when it's sent or ready."""
    return _order_progress_email(order, CONFIRMED)


def order_dispatched_email(order: Orders) -> Email:
    """Sent when staff mark a delivery order as sent, with its tracking number if it has one."""
    return _order_progress_email(order, SENT)


def order_ready_email(order: Orders) -> Email:
    """Sent when staff mark a collection order as ready to collect."""
    return _order_progress_email(order, READY)


def _order_progress_email(order: Orders, stage: str) -> Email:
    first_name = _first_name(order)
    branch = BRANCHES.get(_value(order.branch), BRANCHES[Branch.LOWDHAM.value])
    charge = charge_for(order)  # only the items we're sending, if some weren't
    total = _money(charge.total)
    tracking_html = tracking_text = ""

    if _value(order.fulfilment) == Fulfilment.DELIVERY.value:
        service = _value(order.delivery_service)
        label, note = DELIVERY_LABELS[DeliveryService(service)] if service else ("Delivery", "")
        local = service == DeliveryService.LOCAL.value
        on_its_way = "out for delivery" if local else "on its way"
        if stage == CONFIRMED:
            subject = f"Your order {order.id} is confirmed"
            heading = "Your order's confirmed."
            intro = f"We're packing it now, and we'll email you again when it's {on_its_way}."
        else:
            subject = f"Your order {order.id} is {on_its_way}"
            heading = f"Your order's packed and {on_its_way}."
            intro = f"{label}. {note}".strip()
            if order.tracking_number and not local:
                url = TRACKING_URL.format(order.tracking_number)
                tracking_html = (
                    f' Your tracking number is <a href="{_e(url)}" style="color:{NAVY};font-weight:700;">'
                    f"{_e(order.tracking_number)}</a>."
                )
                tracking_text = f" Your tracking number is {order.tracking_number}: {url}"
        where_heading = "Delivering to"
        where_lines = _address_lines(
            order.shipping_name or order.name, order.address_line_1, order.address_line_2,
            order.town, order.city, order.postcode,
        )
        delivery_row = (label, "Free" if not charge.delivery else _money(charge.delivery))
    else:
        if stage == CONFIRMED:
            subject = f"Your order {order.id} is confirmed"
            heading = "Your order's confirmed."
            intro = (
                f"We're getting it ready at {branch.name}, and we'll email you again when you can collect it. "
                "Please wait for that email before you come in."
            )
        else:
            subject = f"Your order {order.id} is ready to collect"
            heading = "Your order's ready to collect."
            intro = f"Pick it up from {branch.name} and tell us order number {order.id}. We're open {branch.hours}."
        where_heading = "Collect from"
        where_lines = [branch.name, branch.street, branch.town, branch.postcode]
        delivery_row = ("Collection", "Free")

    vat = _vat_included(order, charge.sent)
    vat_text = f"Prices include VAT{f' (VAT of {_money(vat)} in the item prices)' if vat else ''}."
    billing_lines = _address_lines(
        order.billing_name, order.billing_address_line_1, order.billing_address_line_2,
        order.billing_town, order.billing_city, order.billing_postcode,
    )
    billing_row = f'<tr><td style="padding:20px 0 0;">{_block("Billing address", billing_lines)}</td></tr>' if billing_lines else ""
    discount_row = _sum_row("Discount", f"-{_money(charge.discount)}") if charge.discount else ""

    name = lambda item: item.product.name if item.product else f"Product {item.item_id}"  # noqa: E731
    them = lambda names: "it" if len(names) == 1 else "them"  # noqa: E731
    if stage == CONFIRMED:
        paid = f"We've taken your payment of {total} through PayPal."
        charged = "You won't be charged anything else for this order."
        if charge.partial:
            declined = [
                name(item) for item in charge.missing
                if item.questionnaire is not None and item.questionnaire.status == QuestionnaireStatus.REJECTED
            ]
            ran_out = [name(item) for item in charge.missing if name(item) not in declined]
            sentences = []
            if ran_out:
                sentences.append(
                    f"Sorry, we'd run out of {_list_words(ran_out)}, so we won't be sending {them(ran_out)} and haven't "
                    f"charged you for {them(ran_out)}."
                )
            if declined:
                sentences.append(
                    f"Our pharmacist decided not to supply {_list_words(declined)}, so we won't be sending "
                    f"{them(declined)} and haven't charged you for {them(declined)}. Call us if you'd like to talk it through."
                )
            charged = " ".join(sentences) + (
                f" PayPal has released the rest of the {_money(order.total)} it was holding. You won't be charged anything "
                "else for this order."
            )
    else:
        paid = f"You've paid {total}."
        charged = "There's nothing to pay when you collect it." if stage == READY else "There's nothing else to pay."
        if charge.partial:
            left_out = [name(item) for item in charge.missing]
            charged += f" As we said when we took your payment, {_list_words(left_out)} isn't included and you weren't charged for {them(left_out)}."
    card_label = {CONFIRMED: f"Order {order.id} confirmed", SENT: f"Order {order.id} sent", READY: f"Order {order.id} ready"}[stage]

    card = f"""  {_card_top(card_label, f"Good news, {first_name}. {heading}", GREEN)}
  <p style="margin:0 0 24px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK};">{_e(intro)}{tracking_html}</p>

  {_mint_note(paid, charged)}

  {_card_heading("Order summary")}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
  {_item_rows(order, charge.sent)}
  {_sum_row("Subtotal", _money(charge.subtotal))}
  {discount_row}
  {_sum_row(delivery_row[0], delivery_row[1])}
  {_sum_row("Total paid", total, strong=True)}
  <tr><td colspan="2" style="font-family:{FONT};padding:4px 0 0;font-size:13px;line-height:1.5;color:{INK_SOFT};">{vat_text}</td></tr>
  </table>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:28px;border-top:1px solid {RULE};">
  <tr><td style="padding:20px 0 0;">{_block(where_heading, where_lines)}</td></tr>
  {billing_row}
  </table>
"""
    discount_text = f"  Discount  -{_money(charge.discount)}\n" if charge.discount else ""
    billing_text = "\nBILLING ADDRESS\n" + "\n".join(billing_lines) + "\n" if billing_lines else ""
    where_text = "\n".join(where_lines)
    text = f"""Good news, {first_name}. {heading}

{intro}{tracking_text}

{paid} {charged}

ORDER {order.id}
{_items_text(order, charge.sent)}
  Subtotal  {_money(charge.subtotal)}
{discount_text}  {delivery_row[0]}  {delivery_row[1]}
  Total paid  {total}
{vat_text}

{where_heading.upper()}
{where_text}
{billing_text}
{_text_footer(order)}"""
    preheader = f"{paid} {intro}" if stage == CONFIRMED else f"{intro}{tracking_text}"
    return Email(subject=subject, html=_page(order, subject, preheader, card), text=text)

# ---------- Order cancelled ----------


def order_cancelled_email(order: Orders, reason: str, out_of_stock: list[int]) -> Email:
    """Sent when staff release the payment. `reason` is one of shop_payments.REASONS."""

    first_name = _first_name(order)
    total = _money(order.total)
    sold_out = [item.product.name for item in order.items if item.item_id in out_of_stock]

    if reason == "customer_request":
        heading = f"{first_name}, we've cancelled your order."
        why = "It's cancelled, as you asked."
    else:
        heading = f"Sorry, {first_name}. We've had to cancel your order."
        if reason == "out_of_stock":
            why = "We can't send it because we've run out of:"
        elif reason == "pharmacist_declined":
            why = "Our pharmacist checked your order and can't supply it. Call us if you'd like to talk it through."
        else:
            why = "We can't supply it this time. Call us if you'd like to know more."

    subject = f"Your order {order.id} has been cancelled"
    not_charged = "You haven't been charged."
    released = f"PayPal is no longer holding the {total} for this order. It can take a few days to show on your bank or card."
    sold_out_html = ""
    if sold_out:
        names = "".join(f'<li style="margin:0 0 4px;">{_e(name)}</li>' for name in sold_out)
        sold_out_html = f'<ul style="margin:0 0 24px;padding:0 0 0 20px;font-family:{FONT};font-size:16px;line-height:1.5;font-weight:700;color:{INK};">{names}</ul>'

    card = f"""  {_card_top(f"Order {order.id} cancelled", heading, INK_SOFT)}
  <p style="margin:0 0 {8 if sold_out else 24}px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK};">{_e(why)}</p>
  {sold_out_html}
  {_mint_note(not_charged, released)}

  {_card_heading("What you ordered")}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
  {_item_rows(order)}
  </table>
"""
    sold_out_text = "".join(f"\n  - {name}" for name in sold_out)
    text = f"""{heading}

{why}{sold_out_text}

{not_charged} {released}

WHAT YOU ORDERED (ORDER {order.id})
{_items_text(order)}

{_text_footer(order)}"""
    return Email(subject=subject, html=_page(order, subject, f"{not_charged} {released}", card), text=text)


# ---------- Order refunded ----------


def order_refunded_email(order: Orders, reason: str) -> Email:
    """Sent when staff cancel an order whose payment was taken. `reason` is one of shop_payments.REASONS."""

    first_name = _first_name(order)
    charge = charge_for(order)
    amount = _money(charge.total)

    if reason == "customer_request":
        heading = f"{first_name}, we've cancelled your order and refunded you."
        why = "It's cancelled, as you asked."
    else:
        heading = f"Sorry, {first_name}. We've had to cancel your order."
        if reason == "out_of_stock":
            why = "We can't send it because we've run out of something in it."
        elif reason == "pharmacist_declined":
            why = "Our pharmacist checked your order and can't supply it. Call us if you'd like to talk it through."
        else:
            why = "We can't supply it this time. Call us if you'd like to know more."

    subject = f"Your order {order.id} has been refunded"
    refunded = f"We've refunded the {amount} you paid."
    when = "It goes back the way you paid through PayPal, and can take a few days to show on your bank or card."

    card = f"""  {_card_top(f"Order {order.id} refunded", heading, INK_SOFT)}
  <p style="margin:0 0 24px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK};">{_e(why)}</p>
  {_mint_note(refunded, when)}

  {_card_heading("What you ordered")}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
  {_item_rows(order, charge.sent)}
  {_sum_row("Refunded", amount, strong=True)}
  </table>
"""
    text = f"""{heading}

{why}

{refunded} {when}

WHAT YOU ORDERED (ORDER {order.id})
{_items_text(order, charge.sent)}
  Refunded  {amount}

{_text_footer(order)}"""
    return Email(subject=subject, html=_page(order, subject, f"{refunded} {when}", card), text=text)


# ---------- Sending ----------


def send_email(to: str, email: Email) -> None:
    settings = OrderEmailSettings()
    client = boto3.client("ses", region_name=settings.region)
    params = {
        "Source": settings.sender,
        "Destination": {"ToAddresses": [to]},
        "Message": {
            "Subject": {"Data": email.subject, "Charset": "UTF-8"},
            "Body": {
                "Html": {"Data": email.html, "Charset": "UTF-8"},
                "Text": {"Data": email.text, "Charset": "UTF-8"},
            },
        },
    }
    if settings.reply_to:
        params["ReplyToAddresses"] = [settings.reply_to]
    client.send_email(**params)


def send_order_received(order_id: int) -> None:
    """Background task after authorisation. Never raises: a failed email mustn't affect the order.
    Opens its own session, since the request's has closed by the time this runs."""
    from database.session import SessionLocal

    if not OrderEmailSettings().enabled:
        return
    try:
        with SessionLocal() as db_session:
            order = db_session.scalar(
                select(Orders)
                .where(Orders.id == order_id)
                .options(
                    selectinload(Orders.items).selectinload(OrderItems.product),
                    selectinload(Orders.items).selectinload(OrderItems.questionnaire),
                )
            )
            if order is None:
                return
            send_email(order.email, order_received_email(order))
            order.events.append(
                OrderEvents(status=order.status, actor="system", note="Order received email sent to the customer.")
            )
            db_session.commit()
    except Exception as error:  # noqa: BLE001 - logged; staff can see no "email sent" event
        logger.warning("Order %s: order received email failed (%s: %s)", order_id, type(error).__name__, error)


def send_order_confirmed(order_id: int) -> None:
    """Background task after staff take the payment."""
    _send_update(order_id, order_confirmed_email, "Order confirmed")


def send_order_dispatched(order_id: int) -> None:
    """Background task after staff mark a delivery order as sent."""
    _send_update(order_id, order_dispatched_email, "Order sent")


def send_order_ready(order_id: int) -> None:
    """Background task after staff mark a collection order as ready."""
    _send_update(order_id, order_ready_email, "Ready to collect")


def send_order_cancelled(order_id: int, reason: str, out_of_stock: list[int]) -> None:
    """Background task after staff release the payment."""
    _send_update(order_id, lambda order: order_cancelled_email(order, reason, out_of_stock), "Order cancelled")


def send_order_refunded(order_id: int, reason: str) -> None:
    """Background task after staff refund the payment."""
    _send_update(order_id, lambda order: order_refunded_email(order, reason), "Order refunded")


def _send_update(order_id: int, build: Callable[[Orders], Email], name: str) -> None:
    """Emails the customer about a change staff made, and puts in the order's history whether it went. Never raises."""
    from database.session import SessionLocal

    try:
        with SessionLocal() as db_session:
            order = db_session.scalar(
                select(Orders)
                .where(Orders.id == order_id)
                .options(
                    selectinload(Orders.items).selectinload(OrderItems.product),
                    selectinload(Orders.items).selectinload(OrderItems.questionnaire),
                )
            )
            if not OrderEmailSettings().enabled:
                note = f"{name} email not sent, as order emails are switched off. Let the customer know."
            else:
                try:
                    send_email(order.email, build(order))
                    note = f"{name} email sent to the customer."
                except Exception as error:  # noqa: BLE001 - the payment has already changed, so tell staff instead
                    # Only the type: the message can quote the customer's address.
                    logger.error("Order %s: %s email failed (%s)", order_id, name.lower(), type(error).__name__)
                    note = f"{name} email couldn't be sent. Let the customer know."
            db_session.add(OrderEvents(order_id=order_id, status=None, actor="system", note=note))
            db_session.commit()
    except Exception as error:  # noqa: BLE001
        logger.error("Order %s: couldn't record the %s email (%s)", order_id, name.lower(), type(error).__name__)
