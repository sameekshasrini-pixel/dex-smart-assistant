"""Shared shopping data models and safe checkout-blocking policies."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ProductOffer:
    """Normalized product or food item across Amazon India, Instamart, and Swiggy."""

    platform: str  # amazon | instamart | swiggy
    title: str
    price_inr: float | None = None
    rating: str = ""
    variants: list[str] = field(default_factory=list)
    specs: dict[str, str] = field(default_factory=dict)
    url: str = ""
    vendor: str = ""


@dataclass(frozen=True, slots=True)
class CartStageItem:
    """Staged cart item awaiting explicit user confirmation (never auto-checked out)."""

    platform: str
    title: str
    quantity: int = 1
    variant: str = "Default"
    price_inr: float | None = None
    url: str = ""
