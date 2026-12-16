"""Crawl input shared by the HTTP API and the Kafka worker."""

from pydantic import BaseModel, Field, field_validator

from crawler.service import MAX_HOURS, normalize_ticker


class CrawlRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=64, examples=["AAPL"])
    hours: int = Field(default=24, ge=1, le=MAX_HOURS, strict=True,
                       description="Publication lookback in hours (rolling window)")

    @field_validator("ticker")
    @classmethod
    def validate_ticker(cls, value: str) -> str:
        return normalize_ticker(value)
