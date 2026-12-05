"""Copying to a new hosted database, which has none of the app's own tables yet. Real PostgreSQL, no model."""
import json
import uuid

import psycopg
import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.rag import store
from pipeline import copy_to_cloud

pytestmark = pytest.mark.integration


@pytest.fixture
def empty_database(database_uri):
    name = f"cloud_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(database_uri, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    base, _, query = database_uri.partition("?")
    yield base.rsplit("/", 1)[0] + f"/{name}" + (f"?{query}" if query else "")
    with psycopg.connect(database_uri, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


def test_the_copy_is_counted_before_the_api_has_ever_started(empty_database, monkeypatch):
    fake = DeterministicFakeEmbedding(size=8)
    monkeypatch.setattr(copy_to_cloud, "get_store",
                        lambda database_uri: store.get_store(database_uri=database_uri, embeddings=fake))
    rows = [(f"chunk-{number}", f"text {number}", {"source": "Leave_Policy.md"}, json.dumps([float(value) for value in fake.embed_query(str(number))]))
            for number in range(3)]
    copy_to_cloud.copy_chunks(rows, empty_database)
    copy_to_cloud.copy_chunks(rows, empty_database)  # safe to run again
    assert copy_to_cloud.count_copied(empty_database) == 3
