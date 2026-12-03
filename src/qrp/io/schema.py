"""Canonical price schema, enforced on every pull before anything reaches the database."""

from __future__ import annotations

import hashlib

import pandas as pd
import pandera.pandas as pa

from qrp.contracts import PRICE_COLUMNS

_positive = pa.Check.gt(0)

PriceSchema = pa.DataFrameSchema(
    {
        "ticker": pa.Column(str, nullable=False),
        "date": pa.Column("datetime64[ns]", nullable=False),
        "open": pa.Column(float, _positive, nullable=True),
        "high": pa.Column(float, _positive, nullable=True),
        "low": pa.Column(float, _positive, nullable=True),
        "close": pa.Column(float, _positive, nullable=True),
        "adj_close": pa.Column(float, _positive, nullable=True),
        "volume": pa.Column(float, pa.Check.ge(0), nullable=True),
    },
    unique=["ticker", "date"],
    coerce=True,
    strict=True,
    ordered=False,
)


def validate_prices(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce to the canonical dtypes and fail loudly (all errors at once) on violations."""
    out = PriceSchema.validate(df[PRICE_COLUMNS].copy(), lazy=True)
    return out.sort_values(["ticker", "date"]).reset_index(drop=True)


def content_hash(df: pd.DataFrame) -> str:
    """Stable 12-hex-digit ID for a dataset: same rows and values -> same snapshot ID."""
    ordered = df[PRICE_COLUMNS].sort_values(["ticker", "date"]).reset_index(drop=True)
    digest = hashlib.sha256(pd.util.hash_pandas_object(ordered, index=False).values.tobytes())
    return digest.hexdigest()[:12]
