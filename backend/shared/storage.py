"""Object store: large datasets and reports, addressed by key.

Locally the keys are paths under data/store/. In production the same keys are S3 object
keys (s3://<bucket>/<key>), so services only ever pass keys to each other, never data.
"""

from pathlib import Path

import pandas as pd

from .settings import STORE_DIR


def path(key: str) -> Path:
    target = (STORE_DIR / key).resolve()
    if STORE_DIR.resolve() not in target.parents:
        raise ValueError(f"Key escapes the store: {key}")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def exists(key: str) -> bool:
    return (STORE_DIR / key).exists()


def put_parquet(key: str, df: pd.DataFrame) -> str:
    df.to_parquet(path(key))
    return key


def get_parquet(key: str) -> pd.DataFrame:
    return pd.read_parquet(path(key))


def put_text(key: str, text: str) -> str:
    path(key).write_text(text, encoding="utf-8")
    return key
