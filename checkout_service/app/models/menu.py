"""
Internal models representing menu data fetched from the database.
Used for server-side validation of checkout items against live menu state.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class MenuModifierOption(BaseModel):
    id: str
    name: dict = Field(default_factory=dict)
    price_cents: int = Field(..., alias="priceCents")

    model_config = {"populate_by_name": True}


class MenuModifier(BaseModel):
    id: str
    name: dict = Field(default_factory=dict)
    max_choices: int = Field(..., alias="maxChoices")
    free_choices: int = Field(..., alias="freeChoices")
    extra_choice_price_cents: int = Field(0, alias="extraChoicePriceCents")
    options: list[MenuModifierOption] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class MenuVariant(BaseModel):
    id: str
    name: dict | str = Field(default_factory=dict)
    price_cents: int = Field(..., alias="priceCents")
    default: bool = False

    model_config = {"populate_by_name": True}


class MenuItem(BaseModel):
    id: str
    name: dict = Field(default_factory=dict)
    price_cents: int = Field(..., alias="priceCents")
    is_available: bool = Field(..., alias="isAvailable")
    variants: list[MenuVariant] = Field(default_factory=list)
    modifiers: list[MenuModifier] = Field(default_factory=list)
    station_tags: list[str] = Field(default_factory=list, alias="stationTags")

    model_config = {"populate_by_name": True}


class Menu(BaseModel):
    id: str = Field(..., alias="_id")
    restaurant_id: str = Field(..., alias="restaurantId")
    location_id: str = Field(default="", alias="locationId")
    name: dict = Field(default_factory=dict)
    items: list[MenuItem] = Field(default_factory=list)
    sales_tax: float = Field(0, alias="salesTax")

    model_config = {"populate_by_name": True}
