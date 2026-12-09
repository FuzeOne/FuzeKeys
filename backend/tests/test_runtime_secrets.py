"""Runtime secret fetch: fake Vault via httpx.MockTransport. Fixtures only."""
import json
import logging

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import runtime_secrets
from app.routers import credentials
from app.runtime_secrets import (
    RuntimeSecretClient,
    RuntimeSecretConfig,
    RuntimeSecretError,
)

SA_JWT = "fixture-sa-jwt-not-real"
VAULT_TOKEN = "fixture-vault-token-not-real"
SECRET_VALUE = "fixture-secret-not-real"


class FakeVault:
    def __init__(self, kv=None, login_status=200, kv_status=200, lease=900):
        self.kv = kv if kv is not None else {"credential_encryption_key": SECRET_VALUE}
        self.login_status = login_status
        self.kv_status = kv_status
        self.lease = lease
        self.logins = []
        self.reads = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/kubernetes/login":
            self.logins.append(json.loads(request.content))
            if self.login_status != 200:
                return httpx.Response(self.login_status, json={"errors": ["denied"]})
            return httpx.Response(
                200,
                json={
                    "auth": {
                        "client_token": VAULT_TOKEN,
                        "lease_duration": self.lease,
                    }
                },
            )
        if request.url.path == "/v1/secret/data/runtime/backend":
            self.reads += 1
            assert request.headers["X-Vault-Token"] == VAULT_TOKEN
            if self.kv_status != 200:
                return httpx.Response(self.kv_status, json={"errors": ["x"]})
            return httpx.Response(200, json={"data": {"data": self.kv}})
        return httpx.Response(404)


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "token"
    p.write_text(SA_JWT + "\n")
    return str(p)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(vault, token_file, clock=None, **kw):
    cfg = RuntimeSecretConfig(
        address="http://vault.test:8200",
        role="fuzekeys-backend",
        token_path=token_file,
        **kw,
    )
    return RuntimeSecretClient(
        cfg, transport=httpx.MockTransport(vault), clock=clock or Clock()
    )


def test_login_uses_sa_token_file_and_reads_kv(token_file):
    vault = FakeVault()
    c = make(vault, token_file)
    assert c.get("runtime/backend", "credential_encryption_key") == SECRET_VALUE
    assert vault.logins == [{"role": "fuzekeys-backend", "jwt": SA_JWT}]


def test_value_cached_until_ttl_then_refetched(token_file):
    vault, clock = FakeVault(), Clock()
    c = make(vault, token_file, clock, cache_ttl=60)
    for _ in range(3):
        c.get("runtime/backend", "credential_encryption_key")
    assert vault.reads == 1 and len(vault.logins) == 1
    clock.t += 61
    c.get("runtime/backend", "credential_encryption_key")
    assert vault.reads == 2
    assert len(vault.logins) == 1  # vault token (lease 900) still valid


def test_relogin_after_lease_expiry_rereads_rotated_jwt(token_file, tmp_path):
    vault, clock = FakeVault(lease=100), Clock()
    c = make(vault, token_file, clock, cache_ttl=10)
    c.get("runtime/backend", "credential_encryption_key")
    (tmp_path / "token").write_text("fixture-rotated-jwt")
    clock.t += 200
    c.get("runtime/backend", "credential_encryption_key")
    assert [login["jwt"] for login in vault.logins] == [SA_JWT, "fixture-rotated-jwt"]


def test_login_denied_fails_closed(token_file):
    c = make(FakeVault(login_status=403), token_file)
    with pytest.raises(RuntimeSecretError, match="login rejected"):
        c.get("runtime/backend", "credential_encryption_key")


def test_kv_403_retries_login_once_then_fails(token_file):
    vault = FakeVault(kv_status=403)
    c = make(vault, token_file)
    with pytest.raises(RuntimeSecretError, match="status 403"):
        c.get("runtime/backend", "credential_encryption_key")
    assert len(vault.logins) == 2


def test_missing_secret_or_key_fails_closed(token_file):
    with pytest.raises(RuntimeSecretError, match="status 404"):
        make(FakeVault(kv_status=404), token_file).get(
            "runtime/backend", "credential_encryption_key"
        )
    with pytest.raises(RuntimeSecretError, match="missing"):
        make(FakeVault(kv={"other": "x"}), token_file).get(
            "runtime/backend", "credential_encryption_key"
        )
    with pytest.raises(RuntimeSecretError, match="empty"):
        make(FakeVault(kv={"credential_encryption_key": ""}), token_file).get(
            "runtime/backend", "credential_encryption_key"
        )


def test_missing_token_file_fails_closed(tmp_path):
    c = make(FakeVault(), str(tmp_path / "nope"))
    with pytest.raises(RuntimeSecretError, match="token file"):
        c.get("runtime/backend", "credential_encryption_key")


def test_vault_unreachable_fails_closed(token_file):
    def boom(request):
        raise httpx.ConnectError("refused")

    cfg = RuntimeSecretConfig("http://v:8200", "r", token_path=token_file)
    c = RuntimeSecretClient(cfg, transport=httpx.MockTransport(boom))
    with pytest.raises(RuntimeSecretError, match="unreachable"):
        c.get("runtime/backend", "credential_encryption_key")


def test_no_secret_material_in_logs_or_errors(token_file, caplog):
    caplog.set_level(logging.DEBUG)
    c = make(FakeVault(), token_file)
    c.get("runtime/backend", "credential_encryption_key")
    with pytest.raises(RuntimeSecretError) as ei:
        make(FakeVault(login_status=403), token_file).get("runtime/backend", "k")
    blob = caplog.text + str(ei.value)
    for needle in (SECRET_VALUE, SA_JWT, VAULT_TOKEN):
        assert needle not in blob


def test_from_env_disabled_and_enabled(monkeypatch):
    assert RuntimeSecretConfig.from_env({}) is None
    assert RuntimeSecretConfig.from_env({"RUNTIME_SECRETS_ENABLED": "false"}) is None
    cfg = RuntimeSecretConfig.from_env(
        {
            "RUNTIME_SECRETS_ENABLED": "true",
            "VAULT_ADDR": "http://v:8200",
            "RUNTIME_SECRETS_ROLE": "r",
        }
    )
    assert cfg.token_path == runtime_secrets.DEFAULT_TOKEN_PATH
    with pytest.raises(RuntimeSecretError):
        RuntimeSecretConfig.from_env({"RUNTIME_SECRETS_ENABLED": "true"})


# --- wiring into the credentials router ---------------------------------


def test_cipher_uses_runtime_key_when_env_key_absent(monkeypatch, token_file):
    key = Fernet.generate_key().decode()
    vault = FakeVault(kv={"credential_encryption_key": key})
    client = make(vault, token_file)
    monkeypatch.setattr(credentials, "ENCRYPTION_KEY", None)
    monkeypatch.setenv("RUNTIME_SECRETS_ENABLED", "true")
    monkeypatch.setattr(credentials, "get_runtime_client", lambda: client)
    token = credentials._get_cipher().encrypt(b"x")
    assert Fernet(key.encode()).decrypt(token) == b"x"


def test_cipher_fails_closed_503_when_runtime_fetch_fails(monkeypatch, token_file):
    client = make(FakeVault(login_status=403), token_file)
    monkeypatch.setattr(credentials, "ENCRYPTION_KEY", None)
    monkeypatch.setenv("RUNTIME_SECRETS_ENABLED", "true")
    monkeypatch.setattr(credentials, "get_runtime_client", lambda: client)
    with pytest.raises(HTTPException) as ei:
        credentials._get_cipher()
    assert ei.value.status_code == 503


def test_flag_off_unset_key_still_503_and_never_calls_vault(monkeypatch):
    monkeypatch.setattr(credentials, "ENCRYPTION_KEY", None)
    monkeypatch.delenv("RUNTIME_SECRETS_ENABLED", raising=False)

    def forbidden():
        raise AssertionError("vault must not be contacted when flag is off")

    monkeypatch.setattr(credentials, "get_runtime_client", forbidden)
    with pytest.raises(HTTPException) as ei:
        credentials._get_cipher()
    assert ei.value.status_code == 503


def test_flag_off_env_key_path_unchanged(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(credentials, "ENCRYPTION_KEY", key)
    monkeypatch.delenv("RUNTIME_SECRETS_ENABLED", raising=False)
    assert isinstance(credentials._get_cipher(), Fernet)
