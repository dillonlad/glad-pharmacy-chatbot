"""
Customer emails for website orders, sent with Amazon SES (the gladpharmacy.com domain is verified).

Order received: sent once, when the PayPal payment is authorised (POST .../authorize). The money is
only held at that point, and staff may still void it, so the email says the order is *received*,
not confirmed, and that another email follows once it is (captured and sent, or ready to collect).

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
from typing import Optional

import boto3
import pytz
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.models import Branch, DeliveryService, Fulfilment, OrderEvents, OrderItems, Orders
from routers.website.checkout.delivery import LABELS as DELIVERY_LABELS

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


def _vat_included(order: Orders) -> Decimal:
    """VAT inside the item prices (prices include VAT at each product's rate)."""
    total = Decimal("0")
    for item in order.items:
        line = item.unit_price * item.quantity
        rate = item.vat_rate or Decimal("0")
        if rate:
            total += line * rate / (100 + rate)
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------- Order received ----------


def order_received_email(order: Orders) -> Email:
    """The 'we've got your order' email. order.items must be loaded with their products."""

    first_name = (order.name or "").split()[0] if order.name else "there"
    placed = (order.created.replace(tzinfo=pytz.utc) if order.created.tzinfo is None else order.created).astimezone(LONDON)
    placed_text = f"{placed.day} {placed:%B %Y}, {placed.hour % 12 or 12}:{placed:%M}{'am' if placed.hour < 12 else 'pm'}"
    delivery = _value(order.fulfilment) == Fulfilment.DELIVERY.value
    service = _value(order.delivery_service)
    branch = BRANCHES.get(_value(order.branch), BRANCHES[Branch.LOWDHAM.value])
    vat = _vat_included(order)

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
    def td(content: str, style: str = "") -> str:
        return f'<td style="font-family:{FONT};{style}">{content}</td>'

    item_rows = "".join(
        f"""<tr>
  {td(f'{_e(item.product.name if item.product else f"Product {item.item_id}")}<br><span style="color:{INK_SOFT};font-size:14px;">{item.quantity} × {_money(item.unit_price)}</span>', f'padding:12px 0;border-bottom:1px solid {RULE};font-size:16px;line-height:1.4;color:{INK};')}
  {td(_money(item.unit_price * item.quantity), f'padding:12px 0 12px 16px;border-bottom:1px solid {RULE};font-size:16px;font-weight:700;color:{INK};text-align:right;white-space:nowrap;vertical-align:top;')}
</tr>"""
        for item in order.items
    )

    def sum_row(label: str, value: str, strong: bool = False) -> str:
        size = "20px" if strong else "16px"
        weight = "700" if strong else "400"
        pad = "14px 0 4px" if strong else "6px 0"
        return f"""<tr>
  {td(_e(label), f'padding:{pad};font-size:{size};font-weight:{weight};color:{INK};')}
  {td(value, f'padding:{pad};font-size:{size};font-weight:700;color:{INK};text-align:right;white-space:nowrap;')}
</tr>"""

    step_rows = "".join(
        f"""<tr>
  <td width="40" valign="top" style="padding:0 0 18px;">
    <div style="width:28px;height:28px;border-radius:14px;background:{GREEN if done else '#ffffff'};border:2px solid {GREEN if done else RULE};color:{'#ffffff' if done else INK_SOFT};font-family:{FONT};font-size:14px;font-weight:700;line-height:28px;text-align:center;">{'&#10003;' if done else n}</div>
  </td>
  {td(f'<strong style="font-size:16px;color:{INK};">{_e(title)}</strong><br><span style="font-size:15px;line-height:1.5;color:{INK_SOFT};">{_e(body)}</span>', 'padding:3px 0 18px 4px;')}
</tr>"""
        for n, (title, body, done) in enumerate(steps, start=1)
    )

    def block(heading: str, lines: list[str], note: str = "") -> str:
        body = "<br>".join(_e(line) for line in lines)
        if note:
            body += f'<br><span style="color:{INK_SOFT};font-size:14px;">{_e(note)}</span>'
        return f"""<p style="margin:0 0 6px;font-family:{FONT};font-size:13px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:{INK_SOFT};">{_e(heading)}</p>
<p style="margin:0;font-family:{FONT};font-size:15px;line-height:1.55;color:{INK};">{body}</p>"""

    help_phones = " or ".join(
        f'<a href="{b.phone_href}" style="color:{BLUE};font-weight:700;text-decoration:none;">{_e(b.phone)}</a> ({_e(b.name.replace("Glad Pharmacy ", ""))})'
        for b in BRANCHES.values()
    )

    html = f"""<!DOCTYPE html>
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
  <p style="margin:0 0 8px;font-family:{FONT};font-size:15px;font-weight:700;color:{GREEN};">Order {order.id} received</p>
  <h1 style="margin:0 0 12px;font-family:Georgia, 'Times New Roman', serif;font-size:28px;line-height:1.2;font-weight:700;color:{NAVY};">Thanks, {_e(first_name)}. We've got your order.</h1>
  <p style="margin:0 0 24px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK};">Your order isn't confirmed yet. We'll check it over and email you again when it's {ready_text}.</p>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{SKY};border-radius:12px;">
  <tr><td style="padding:16px 18px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
    <tr>
      {td(f'<span style="font-size:13px;color:{INK_SOFT};">Order number</span><br><strong style="font-size:20px;color:{NAVY};">{order.id}</strong>', 'padding-right:12px;')}
      {td(f'<span style="font-size:13px;color:{INK_SOFT};">Placed</span><br><span style="font-size:15px;color:{INK};">{_e(placed_text)}</span>', 'text-align:right;')}
    </tr>
    </table>
  </td></tr>
  </table>

  <h2 style="margin:28px 0 14px;font-family:Georgia, 'Times New Roman', serif;font-size:20px;color:{NAVY};">What happens next</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{step_rows}</table>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{MINT};border-radius:12px;">
  <tr>{td(f'<strong style="color:{INK};">PayPal is holding {_money(order.total)} for this order.</strong> We only take it once your order is confirmed. If we can\'t supply your order, we release the hold and you won\'t be charged.', f'padding:14px 18px;font-size:15px;line-height:1.55;color:{INK};')}</tr>
  </table>

  <h2 style="margin:32px 0 4px;font-family:Georgia, 'Times New Roman', serif;font-size:20px;color:{NAVY};">Order summary</h2>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
  {item_rows}
  {sum_row("Subtotal", _money(order.subtotal))}
  {sum_row(delivery_row[0], delivery_row[1])}
  {sum_row("Total", _money(order.total), strong=True)}
  <tr><td colspan="2" style="font-family:{FONT};padding:4px 0 0;font-size:13px;line-height:1.5;color:{INK_SOFT};">Prices include VAT{f" (VAT of {_money(vat)} in the item prices)" if vat else ""}. Paid by PayPal once your order is confirmed.</td></tr>
  </table>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:28px;border-top:1px solid {RULE};">
  <tr><td style="padding:20px 0 0;">{block(where_heading, where_lines, service_label + (". " + service_note if service_note else "") if delivery else service_note)}</td></tr>
  <tr><td style="padding:20px 0 0;">{block("Billing address", billing_lines)}</td></tr>
  </table>
</td></tr>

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

    # ----- Plain text -----
    items_text = "\n".join(
        f"  {item.quantity} x {item.product.name if item.product else f'Product {item.item_id}'}  {_money(item.unit_price * item.quantity)}"
        for item in order.items
    )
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
{items_text}
  Subtotal  {_money(order.subtotal)}
  {delivery_row[0]}  {delivery_row[1]}
  Total  {_money(order.total)}
Prices include VAT{f" (VAT of {_money(vat)} in the item prices)" if vat else ""}.

{where_heading.upper()}
{chr(10).join(where_lines)}
{service_label if delivery else ""}{(". " + service_note) if delivery and service_note else service_note if not delivery else ""}

BILLING ADDRESS
{chr(10).join(billing_lines)}

Questions about your order? Call us on {" or ".join(f"{b.phone} ({b.name.replace('Glad Pharmacy ', '')})" for b in BRANCHES.values())} and quote order number {order.id}.

Glad Pharmacy, G.M. Lad Ltd
{SITE_URL}
"""
    return Email(subject=subject, html=html, text=text)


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
                .options(selectinload(Orders.items).selectinload(OrderItems.product))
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
