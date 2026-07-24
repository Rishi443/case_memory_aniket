from __future__ import annotations

import sqlite3

import pytest

from db import connect, migrate
from fact_engine import bind_connection


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = connect(":memory:")
    migrate(c)
    with bind_connection(c):
        yield c
