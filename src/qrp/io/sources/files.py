"""File adapter: client-supplied CSV/Parquet, or the frozen golden dataset."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from qrp.contracts import PRICE_COLUMNS


class FileSource:
    name = "file"

    def fetch_prices(self, universe: list[str], start: date, end: date, path: str = "", **_):
        if not path:
            raise ValueError("The file source needs data.params.path")
        p = Path(path)
        df = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p, parse_dates=["date"])
        df["date"] = pd.to_datetime(df["date"])
        mask = (df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))
        if universe:
            mask &= df["ticker"].isin(universe)
        return df.loc[mask, PRICE_COLUMNS].reset_index(drop=True)
