from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row

from app.config import DATABASE_URL


def db() -> Iterator[psycopg.Connection]:
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=5) as connection:
        yield connection
