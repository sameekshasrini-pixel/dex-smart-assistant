"""DEX Shopping & Ordering Assistant (checkout-safe)."""

from dex.shopping.amazon import AmazonIndiaAssistant
from dex.shopping.instamart import SwiggyInstamartAssistant
from dex.shopping.models import CartStageItem, ProductOffer
from dex.shopping.shopping_manager import ShoppingManager
from dex.shopping.swiggy import SwiggyFoodAssistant

__all__ = [
    "AmazonIndiaAssistant",
    "CartStageItem",
    "ProductOffer",
    "ShoppingManager",
    "SwiggyFoodAssistant",
    "SwiggyInstamartAssistant",
]
