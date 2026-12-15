"""
Delivery options and charges for website orders.

- Within SHOP_FREE_DELIVERY_MILES (default 5, straight line) of either pharmacy: our own delivery
  (LOCAL), free, within 1-2 working days. No other option is offered.
- Otherwise Royal Mail, priced as a small parcel (up to 2kg), the customer's choice of:
  First Class, Second Class, or Second Class Signed For.
  When the subtotal (after sale prices) is SHOP_FREE_DELIVERY_OVER (default £40) or more, Second
  Class is free and the other two cost only the difference over Second Class.

Prices are settings (VAT included), defaulting to Royal Mail's public online small-parcel prices
in December 2026: SHOP_FIRST_CLASS_PRICE, SHOP_SECOND_CLASS_PRICE, SHOP_SECOND_CLASS_SIGNED_PRICE.

Postcodes are located with postcodes.io (free; ONS postcode data). Only the postcode is sent.
If the lookup fails or the postcode isn't found, the address isn't treated as local, so the
Royal Mail options are offered (and the failure is logged).
"""

from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from logging import getLogger
from math import asin, cos, radians, sin, sqrt
from typing import Optional
from urllib.parse import quote

import httpx
from pydantic_settings import BaseSettings

from database.models import DeliveryService

logger = getLogger("fastapi")

ZERO = Decimal("0.00")
EARTH_RADIUS_MILES = 3958.8

# Branch locations (postcode centroids, from postcodes.io).
BRANCH_LOCATIONS = {
    "lowdham": (53.010643, -1.003591),  # NG14 7AB
    "calverton": (53.03719, -1.081963),  # NG14 6FP
}

ROYAL_MAIL = (DeliveryService.SECOND_CLASS, DeliveryService.FIRST_CLASS, DeliveryService.SECOND_CLASS_SIGNED)

LABELS = {
    DeliveryService.LOCAL: ("Free local delivery", "We'll bring it to you within 1 to 2 working days."),
    DeliveryService.SECOND_CLASS: ("Royal Mail Second Class", "Usually arrives within 3 working days."),
    DeliveryService.FIRST_CLASS: ("Royal Mail First Class", "Aims to arrive the next working day."),
    DeliveryService.SECOND_CLASS_SIGNED: (
        "Royal Mail Second Class Signed For",
        "Usually within 3 working days. Someone signs for it when it arrives.",
    ),
}


class DeliverySettings(BaseSettings):

    class Config:
        env_prefix = "shop_"
        case_sensitive = False

    # Royal Mail small parcel (up to 2kg) prices in GBP, VAT included.
    first_class_price: Decimal = Decimal("5.70")
    second_class_price: Decimal = Decimal("4.40")
    second_class_signed_price: Decimal = Decimal("6.00")
    # SHOP_FREE_DELIVERY_OVER: subtotal (GBP) from which Second Class is free.
    free_delivery_over: Decimal = Decimal("40.00")
    # SHOP_FREE_DELIVERY_MILES: straight-line miles from either pharmacy for our own free delivery.
    free_delivery_miles: float = 5.0
    # SHOP_POSTCODE_LOOKUP_URL: postcodes.io (or a self-hosted copy).
    postcode_lookup_url: str = "https://api.postcodes.io"

    def price(self, service: DeliveryService) -> Decimal:
        return {
            DeliveryService.LOCAL: ZERO,
            DeliveryService.FIRST_CLASS: self.first_class_price,
            DeliveryService.SECOND_CLASS: self.second_class_price,
            DeliveryService.SECOND_CLASS_SIGNED: self.second_class_signed_price,
        }[service]


@dataclass(frozen=True)
class DeliveryOption:
    service: DeliveryService
    charge: Decimal
    full_price: Decimal

    @property
    def label(self) -> str:
        return LABELS[self.service][0]

    @property
    def description(self) -> str:
        return LABELS[self.service][1]


def miles_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in miles (haversine)."""
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * asin(sqrt(h))


@lru_cache(maxsize=2048)
def _locate_cached(base_url: str, postcode: str) -> Optional[tuple[float, float]]:
    response = httpx.get(f"{base_url}/postcodes/{quote(postcode)}", timeout=4.0)
    if response.status_code == 404:
        return None  # not a live postcode; cached, it won't become one
    response.raise_for_status()
    result = response.json().get("result") or {}
    if result.get("latitude") is None or result.get("longitude") is None:
        return None
    return float(result["latitude"]), float(result["longitude"])


def locate_postcode(postcode: str) -> Optional[tuple[float, float]]:
    """(latitude, longitude) for a UK postcode, or None if unknown or the lookup failed."""
    settings = DeliverySettings()
    try:
        return _locate_cached(settings.postcode_lookup_url.rstrip("/"), postcode.upper())
    except (httpx.HTTPError, ValueError) as error:
        # Not cached (lru_cache skips raised calls), so the next order tries again.
        logger.warning("Postcode lookup failed (%s); offering Royal Mail.", type(error).__name__)
        return None


def miles_to_nearest_branch(postcode: str) -> Optional[float]:
    location = locate_postcode(postcode)
    if location is None:
        return None
    return min(miles_between(location, branch) for branch in BRANCH_LOCATIONS.values())


def delivery_options(subtotal: Decimal, postcode: str) -> list[DeliveryOption]:
    """The delivery options for a delivery address, cheapest first."""
    settings = DeliverySettings()
    miles = miles_to_nearest_branch(postcode)
    if miles is not None and miles <= settings.free_delivery_miles:
        return [DeliveryOption(DeliveryService.LOCAL, ZERO, ZERO)]

    free_second = subtotal >= settings.free_delivery_over
    second = settings.second_class_price
    options = []
    for service in ROYAL_MAIL:
        full = settings.price(service)
        charge = max(full - second, ZERO) if free_second else full
        options.append(DeliveryOption(service, charge, full))
    return options


def choose_delivery(subtotal: Decimal, postcode: str, wanted: Optional[DeliveryService]) -> Optional[DeliveryOption]:
    """The option for an order. A local address always gets LOCAL, whatever was asked for.
    None if the address isn't local and the wanted service isn't offered (or none was given)."""
    options = delivery_options(subtotal, postcode)
    if options[0].service == DeliveryService.LOCAL:
        return options[0]
    return next((option for option in options if option.service == wanted), None)
