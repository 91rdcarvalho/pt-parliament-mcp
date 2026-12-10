from pathlib import Path

import pytest

from pt_parliament_mcp import queries as Q
from pt_parliament_mcp.db import connect
from pt_parliament_mcp.ingest import build_database

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("db") / "mini.db"
    build_database([FIXTURES / "mini_initiatives.json"], path, topics_csv=FIXTURES / "mini_topics.csv")
    return path


@pytest.fixture()
def conn(db_path):
    c = Q.prepare(connect(db_path, read_only=True))
    yield c
    c.close()
