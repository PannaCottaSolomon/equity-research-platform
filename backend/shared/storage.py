"""Object storage for large data, addressed by key: raw/, hdb/, features/, runs/, reports/.

S3 (MinIO in Docker Compose) when S3_ENDPOINT is set, otherwise the folder data/lake/.
Keys are identical in both, so services pass keys to each other, never data. Parquet files
are read with pyarrow and queried with DuckDB, without any database server.
"""

import io
import json
from urllib.parse import urlsplit

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq

from .settings import DATA_DIR, S3_ACCESS_KEY, S3_BUCKET, S3_ENDPOINT, S3_REGION, S3_SECRET_KEY

_fs: pafs.FileSystem | None = None
_root = ""


def _filesystem() -> tuple[pafs.FileSystem, str]:
    global _fs, _root
    if _fs is None:
        if S3_ENDPOINT:
            url = urlsplit(S3_ENDPOINT)
            _fs = pafs.S3FileSystem(access_key=S3_ACCESS_KEY or None, secret_key=S3_SECRET_KEY or None,
                                    endpoint_override=url.netloc, scheme=url.scheme or "https",
                                    region=S3_REGION, allow_bucket_creation=True)
            _root = S3_BUCKET
            try:
                _fs.create_dir(_root)  # creates the bucket on first use
            except OSError:
                pass
        else:
            _fs, _root = pafs.LocalFileSystem(), (DATA_DIR / "lake").as_posix()
            _fs.create_dir(_root, recursive=True)
    return _fs, _root


def _path(key: str) -> str:
    key = key.strip("/")
    if ".." in key.split("/"):
        raise ValueError(f"Invalid key: {key}")
    return f"{_filesystem()[1]}/{key}"


def uri(key: str) -> str:
    """Where a key lives, for messages and manifests (s3://bucket/key or a local path)."""
    return f"s3://{S3_BUCKET}/{key}" if S3_ENDPOINT else _path(key)


def exists(key: str) -> bool:
    fs, _ = _filesystem()
    return fs.get_file_info(_path(key)).type != pafs.FileType.NotFound


def list_keys(prefix: str) -> list[str]:
    fs, root = _filesystem()
    selector = pafs.FileSelector(_path(prefix), recursive=True, allow_not_found=True)
    return sorted(info.path[len(root) + 1:] for info in fs.get_file_info(selector)
                  if info.type == pafs.FileType.File)


def put_bytes(key: str, data: bytes) -> str:
    fs, _ = _filesystem()
    path = _path(key)
    if not S3_ENDPOINT:
        fs.create_dir(path.rsplit("/", 1)[0], recursive=True)
    with fs.open_output_stream(path) as out:
        out.write(data)
    return key


def get_bytes(key: str) -> bytes:
    fs, _ = _filesystem()
    with fs.open_input_stream(_path(key)) as src:
        return src.read()


def put_json(key: str, obj) -> str:
    from .db import dumps

    return put_bytes(key, dumps(obj).encode())


def get_json(key: str):
    return json.loads(get_bytes(key))


def put_text(key: str, text: str) -> str:
    return put_bytes(key, text.encode("utf-8"))


def put_parquet(key: str, df: pd.DataFrame) -> str:
    buffer = io.BytesIO()
    df.to_parquet(buffer, index=isinstance(df.index, pd.DatetimeIndex) or df.index.name is not None)
    return put_bytes(key, buffer.getvalue())


def get_parquet(key: str) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(get_bytes(key)))


def read_table(keys: list[str]) -> pa.Table:
    """Several Parquet files (e.g. every file a snapshot lists) as one Arrow table."""
    fs, _ = _filesystem()
    tables = [pq.read_table(_path(k), filesystem=fs) for k in keys]
    return pa.concat_tables(tables, promote_options="default") if tables else pa.table({})


def sql(query: str, **tables) -> pd.DataFrame:
    """Run DuckDB SQL over Arrow tables or DataFrames passed by name, e.g. sql("... FROM p", p=t)."""
    con = duckdb.connect()
    try:
        for name, table in tables.items():
            con.register(name, table)
        return con.execute(query).df()
    finally:
        con.close()
