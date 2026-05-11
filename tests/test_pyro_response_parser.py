import json
import os

import httpx

os.environ.setdefault("PYRO_BASE_URL", "https://example.invalid")
os.environ.setdefault("PYRO_API_KEY", "test")
os.environ.setdefault("PYRO_LOGIN_ID", "test")
os.environ.setdefault("PYRO_PASSWORD", "test")
os.environ.setdefault("PYRO_SECRET_KEY", "test")
os.environ.setdefault("ORACLE_USER", "test")
os.environ.setdefault("ORACLE_PASSWORD", "test")
os.environ.setdefault("ORACLE_DSN", "localhost:1521/test")
os.environ.setdefault("PG_HOST", "localhost")
os.environ.setdefault("PG_DATABASE", "test")
os.environ.setdefault("PG_USER", "test")
os.environ.setdefault("PG_PASSWORD", "test")
os.environ.setdefault("CALLBACK_BASE_URL", "https://example.invalid/smpyro")

from app.encryption import encrypt
from app.pyro_client import _parse_pyro_response


def test_parse_pyro_response_plain_json():
    response = httpx.Response(200, json={"statusCode": 2000, "status": "SUCCESS"})

    assert _parse_pyro_response(response, "TEST")["statusCode"] == 2000


def test_parse_pyro_response_encrypted_fallback(monkeypatch):
    secret = "parser-secret"
    body = {"statusCode": 2002, "status": "REGISTERED"}
    encrypted = encrypt(json.dumps(body), secret)
    response = httpx.Response(200, content=encrypted)

    monkeypatch.setattr("app.pyro_client.settings.pyro_secret_key", secret)

    assert _parse_pyro_response(response, "TEST")["statusCode"] == 2002
