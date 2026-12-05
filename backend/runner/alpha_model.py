"""The interface a function-mode model implements: a thin adapter around the quants' code.

The sandbox calls generate() once per rebalance date. `inputs` holds only the features the
contract declares, only up to that date, and only the look-back window:

    date        security_id   ticker   ret_1d   ...
    2024-01-02  SEC000001     AAPL     0.0041

It returns raw scores as a DataFrame: rows are dates, columns are security IDs, higher means
more attractive. The sandbox keeps the last row (the rebalance date), z-scores it, and checks it.
"""

from abc import ABC, abstractmethod

import pandas as pd


class AlphaModel(ABC):
    @abstractmethod
    def generate(self, inputs: pd.DataFrame, params: dict) -> pd.DataFrame: ...
