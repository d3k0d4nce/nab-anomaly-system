import pytest
from fastapi import HTTPException

from nab_system.core import security as auth
from nab_system.core.security import (
    ADMIN_ROLE,
    DUTY_ROLE,
    default_users,
    hash_password,
    role_allows,
    verify_password,
)
from nab_system.api.dependencies import authorize_user


def test_password_hash_roundtrip():
    encoded = hash_password("s3cret!", iterations=1000)
    assert encoded.startswith("pbkdf2_sha256$1000$")
    assert verify_password("s3cret!", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("s3cret!", None)
    assert not verify_password("s3cret!", "garbage")


def test_role_hierarchy_allows_admin_everywhere_but_operator_cannot_observe():
    assert role_allows("operator", "operator")
    assert role_allows("admin", "operator")
    assert role_allows("admin", "admin")
    assert not role_allows("operator", "admin")
    assert not role_allows("viewer", "operator")
    assert not role_allows("unknown", "operator")


def test_access_denied_without_session_and_for_insufficient_role():
    with pytest.raises(HTTPException) as missing:
        authorize_user(None, DUTY_ROLE)
    assert missing.value.status_code == 401

    operator = {"login": "operator", "role": DUTY_ROLE}
    with pytest.raises(HTTPException) as forbidden:
        authorize_user(operator, ADMIN_ROLE)
    assert forbidden.value.status_code == 403

    assert authorize_user(operator, DUTY_ROLE) is operator
    assert authorize_user({"login": "admin", "role": ADMIN_ROLE}, ADMIN_ROLE)[
        "login"
    ] == "admin"


def test_default_users_include_operator_and_admin():
    users = default_users()
    assert {user["role"] for user in users} == {DUTY_ROLE, ADMIN_ROLE}
    assert all(user["is_on_duty"] is False for user in users)


def test_authenticate_normalizes_login_and_strips_password_hash(monkeypatch):
    seen = {}

    def fake_fetch(conn, login):
        seen["login"] = login
        return {
            "engineer_id": 1,
            "full_name": "Дежурный",
            "login": login,
            "role": DUTY_ROLE,
            "is_active": True,
            "password_hash": hash_password("password123", iterations=1000),
        }

    monkeypatch.setattr(auth.repo, "fetch_user_by_login", fake_fetch)
    user = auth.authenticate(object(), "  Operator  ", "password123")
    assert seen["login"] == "operator"
    assert user is not None
    assert user["login"] == "operator"
    assert "password_hash" not in user
    assert auth.authenticate(object(), "operator", "wrong") is None


def test_create_operator_normalizes_fields_and_hashes_password(monkeypatch):
    created = {}
    monkeypatch.setattr(auth.repo, "fetch_user_by_login", lambda conn, login: None)
    monkeypatch.setattr(
        auth.repo, "fetch_user_by_full_name", lambda conn, name: None
    )

    def fake_create(conn, user):
        created.update(user)
        return {"engineer_id": 1, **user}

    monkeypatch.setattr(auth.repo, "create_user", fake_create)

    result = auth.create_operator(
        object(), "  Иван Петров  ", " New.User ", "password123", " mail@example.com "
    )

    assert result["engineer_id"] == 1
    assert created["full_name"] == "Иван Петров"
    assert created["login"] == "new.user"
    assert created["contact"] == "mail@example.com"
    assert created["role"] == DUTY_ROLE
    assert created["is_active"] is True
    assert created["is_on_duty"] is False
    assert verify_password("password123", created["password_hash"])


def test_create_operator_rejects_short_password(monkeypatch):
    monkeypatch.setattr(auth.repo, "fetch_user_by_login", lambda conn, login: None)
    with pytest.raises(ValueError, match="Пароль"):
        auth.create_operator(object(), "Иван", "ivan", "short")


def test_create_operator_rejects_invalid_login(monkeypatch):
    with pytest.raises(ValueError, match="Логин"):
        auth.create_operator(object(), "Иван", "имя!", "password123")


def test_create_operator_rejects_duplicate_login(monkeypatch):
    monkeypatch.setattr(
        auth.repo, "fetch_user_by_login", lambda conn, login: {"engineer_id": 2}
    )
    with pytest.raises(ValueError, match="логином"):
        auth.create_operator(object(), "Иван", "ivan", "password123")


def test_create_operator_rejects_duplicate_full_name(monkeypatch):
    monkeypatch.setattr(auth.repo, "fetch_user_by_login", lambda conn, login: None)
    monkeypatch.setattr(
        auth.repo,
        "fetch_user_by_full_name",
        lambda conn, name: {"engineer_id": 2},
    )
    with pytest.raises(ValueError, match="именем"):
        auth.create_operator(object(), "Иван", "ivan", "password123")
