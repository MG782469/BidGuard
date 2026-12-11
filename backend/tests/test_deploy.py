"""Hosting adaptations: platform database URLs, platform-generated secrets, database file storage."""

from app.config import normalise_db_url
from tests.conftest import SHAKTI_COMPLIANT, demo_tender_id, submit_bid


def test_platform_database_urls_get_the_psycopg_driver():
    assert normalise_db_url("postgres://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"
    assert normalise_db_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalise_db_url("postgresql+psycopg://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalise_db_url("sqlite:///x.db") == "sqlite:///x.db"


def test_any_platform_secret_works_as_field_key(monkeypatch):
    from app.security import crypto

    monkeypatch.setattr(crypto.settings, "field_key", "A-random+platform/secret==")
    crypto._fernet.cache_clear()
    try:
        assert crypto.decrypt_text(crypto.encrypt_text("AAECS1234K")) == "AAECS1234K"
    finally:
        crypto._fernet.cache_clear()


def test_database_storage_round_trip(client, officer, shakti, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "storage", "db")
    report = submit_bid(client, shakti, demo_tender_id(client, officer), SHAKTI_COMPLIANT)
    assert {e["state"] for e in report["evaluations"]} == {"VERIFIED"}
    doc = report["documents"][0]["id"]
    assert client.get(f"/api/documents/{doc}/download", headers=shakti).content.startswith(b"%PDF")
