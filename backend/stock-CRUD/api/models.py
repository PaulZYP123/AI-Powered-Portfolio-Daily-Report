import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

UserID = Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[^/\s]+$')]
EmailAddress = Annotated[str, Field(min_length=3, max_length=320, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')]

def normalize_ticker(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r'[A-Z0-9^][A-Z0-9.^=-]{0,31}', value):
        raise ValueError('Ticker must be 1–32 letters/digits or . ^ = -')
    return value

class SubscriptionDetails(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    username: str = Field(min_length=1, max_length=200)
    ticker: str

    @field_validator('ticker')
    @classmethod
    def ticker_format(cls, value):
        return normalize_ticker(value)

class StockUpdate(SubscriptionDetails):
    email: EmailAddress

class Stock(StockUpdate):
    userid: UserID

class DeleteStocksByEmail(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    email: EmailAddress
