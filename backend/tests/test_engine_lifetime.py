"""A replaced query engine is closed once, when its last request ends (docs/design/d4-request-path.md).

Left to the garbage collector, its DuckDB database was destroyed on whichever thread dropped the last reference, and
that aborted the process in some of the runs of test_version_swap.py.
"""

import logging

import duckdb
import pytest

from app.services.query_engine import CatalogQueryEngine


@pytest.fixture
def old_engine(monkeypatch) -> CatalogQueryEngine:
    monkeypatch.setattr(CatalogQueryEngine, "_instance", None)
    return CatalogQueryEngine.get_instance()


def test_a_replaced_engine_nobody_uses_is_closed_by_the_reload(old_engine) -> None:
    new = CatalogQueryEngine.reload_instance()
    assert old_engine.conn is None
    assert CatalogQueryEngine.get_instance() is new
    assert new.count_records() > 0


def test_a_replaced_engine_stays_open_until_its_last_request_ends(old_engine) -> None:
    first, second = CatalogQueryEngine.pinned(), CatalogQueryEngine.pinned()
    first.__enter__()
    second.__enter__()
    CatalogQueryEngine.reload_instance()
    assert CatalogQueryEngine.get_instance() is old_engine  # this request keeps the version it started with
    assert old_engine.count_records() > 0
    second.__exit__(None, None, None)
    assert old_engine.conn is not None, "closed while a request still used it"
    first.__exit__(None, None, None)
    assert old_engine.conn is None


def test_the_served_engine_is_not_closed_when_a_request_ends(old_engine) -> None:
    with CatalogQueryEngine.pinned():
        pass
    assert old_engine.count_records() > 0


def test_a_request_does_not_fail_when_the_replaced_engine_cannot_be_closed(old_engine, monkeypatch, caplog) -> None:
    def refuse() -> None:
        raise duckdb.Error("connection is busy")

    with caplog.at_level(logging.WARNING), CatalogQueryEngine.pinned():
        CatalogQueryEngine.reload_instance()
        monkeypatch.setattr(old_engine, "close", refuse)
    assert "could not be closed" in caplog.text
