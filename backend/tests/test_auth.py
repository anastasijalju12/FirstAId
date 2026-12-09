"""Login, logout, session expiry, inactive users, throttling, user management guards and acting user."""

from datetime import timedelta

import jwt

from app.core.security import COOKIE_NAME
from tests.conftest import ADMIN_EMAIL, TEST_PASSWORD
from tests.helpers import create_medicine, receive


def all_api_routes():
    import re

    from app.main import app

    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/api/v1"):
            for method in ops:
                yield method.upper(), re.sub(r"\{[^}]+\}", "1", path)


PUBLIC = {("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/logout")}


def test_everything_needs_login_except_health_and_login(anon_client):
    assert anon_client.get("/health").status_code == 200
    checked = 0
    for method, path in all_api_routes():
        if (method, path) in PUBLIC:
            continue
        r = anon_client.request(method, path, json={})
        assert r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked > 40


def test_login_me_logout(anon_client, admin):
    bad = anon_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Wrong email or password"
    unknown = anon_client.post("/api/v1/auth/login", json={"email": "nobody@x.example", "password": "whatever-1"})
    assert unknown.status_code == 401 and unknown.json()["detail"] == "Wrong email or password"

    r = anon_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL.upper(), "password": TEST_PASSWORD})
    assert r.status_code == 200 and r.json()["role"] == "ADMIN"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and f"{COOKIE_NAME}=" in cookie
    assert anon_client.get("/api/v1/auth/me").json()["email"] == ADMIN_EMAIL
    assert anon_client.post("/api/v1/auth/logout").status_code == 204
    assert anon_client.get("/api/v1/auth/me").status_code == 401


def test_expired_or_forged_token_is_rejected(anon_client, admin):
    from app.core import security

    secret = security._secret()
    expired = jwt.encode({"sub": str(admin["id"]), "sv": 1, "exp": 1}, secret, algorithm="HS256")
    anon_client.cookies.set(COOKIE_NAME, expired)
    assert anon_client.get("/api/v1/auth/me").status_code == 401
    forged = jwt.encode({"sub": str(admin["id"]), "sv": 1, "exp": 9999999999}, "not-the-secret", algorithm="HS256")
    anon_client.cookies.set(COOKIE_NAME, forged)
    assert anon_client.get("/api/v1/auth/me").status_code == 401
    good = jwt.encode({"sub": str(admin["id"]), "sv": 1, "exp": 9999999999}, secret, algorithm="HS256")
    anon_client.cookies.set(COOKIE_NAME, good)
    assert anon_client.get("/api/v1/auth/me").status_code == 200


def test_session_expires_after_configured_hours(admin, monkeypatch):
    from app.core import security

    token, max_age = security.create_session_token(admin["id"], 1)
    assert max_age == 8 * 3600
    claims = jwt.decode(token, security._secret(), algorithms=["HS256"])
    assert timedelta(seconds=claims["exp"] - claims["iat"]) == timedelta(hours=8)


def test_inactive_user_and_password_reset_end_sessions(client, make_user, login_as, world):
    local = make_user("nurse@test.example", "LOCAL_USER", world["ward"])
    nurse = login_as(local["email"])
    assert nurse.get("/api/v1/auth/me").status_code == 200

    u = client.get(f"/api/v1/users/{local['id']}").json()
    client.post(f"/api/v1/users/{local['id']}/password", json={"password": "a-new-password-1"})
    assert nurse.get("/api/v1/auth/me").status_code == 401  # old session ends
    nurse = login_as(local["email"], "a-new-password-1")

    u = client.get(f"/api/v1/users/{local['id']}").json()
    r = client.patch(f"/api/v1/users/{local['id']}", json={"version": u["version"], "is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert nurse.get("/api/v1/auth/me").status_code == 401
    again = nurse.post("/api/v1/auth/login", json={"email": local["email"], "password": "a-new-password-1"})
    assert again.status_code == 401  # inactive users cannot log in (same message as a wrong password)


def test_failed_logins_are_slowed_down(anon_client, admin, db, monkeypatch):
    from app.services import user_service

    for _ in range(5):
        assert anon_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": "nope-nope"}).status_code == 401
    r = anon_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": TEST_PASSWORD})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1  # even the right password must wait
    assert user_service.failed_login_count(db, ADMIN_EMAIL) == 5
    # Once the wait is over, a correct login works and clears the counter.
    monkeypatch.setattr(user_service, "_wait_seconds", lambda failed: 0)
    assert anon_client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": TEST_PASSWORD}).status_code == 200
    db.expire_all()
    assert user_service.failed_login_count(db, ADMIN_EMAIL) == 0
    assert [user_service._wait_seconds(n) for n in (4, 5, 6, 7, 30)] == [0, 0, 0, 0, 0]  # patched
    monkeypatch.undo()
    assert [user_service._wait_seconds(n) for n in (4, 5, 6, 7, 30)] == [0, 2, 4, 8, 900]


def test_user_management_guards(client, admin, world):
    r = client.post("/api/v1/users", json={"email": "Ward.Nurse@Test.example", "full_name": "Ward Nurse",
                                           "role": "LOCAL_USER", "location_id": world["ward"], "password": "long-enough-1"})
    assert r.status_code == 201 and r.json()["email"] == "ward.nurse@test.example"
    assert client.post("/api/v1/users", json={"email": "ward.nurse@test.example", "full_name": "Dup", "role": "ADMIN",
                                              "password": "long-enough-1"}).status_code == 409
    assert client.post("/api/v1/users", json={"email": "x@test.example", "full_name": "X", "role": "LOCAL_USER",
                                              "password": "long-enough-1"}).status_code == 422  # needs a location
    assert client.post("/api/v1/users", json={"email": "y@test.example", "full_name": "Y", "role": "ADMIN",
                                              "password": "short"}).status_code == 422

    me = client.get(f"/api/v1/users/{admin['id']}").json()
    r = client.patch(f"/api/v1/users/{admin['id']}", json={"version": me["version"], "is_active": False})
    assert r.status_code == 409 and "yourself" in r.json()["detail"]
    r = client.patch(f"/api/v1/users/{admin['id']}", json={"version": me["version"], "role": "LOCAL_USER",
                                                          "location_id": world["ward"]})
    assert r.status_code == 409

    # Another admin cannot remove the last active admin either.
    second = client.post("/api/v1/users", json={"email": "admin2@test.example", "full_name": "Second", "role": "ADMIN",
                                                "password": "long-enough-1"}).json()
    sec = client.get(f"/api/v1/users/{second['id']}").json()
    assert client.patch(f"/api/v1/users/{second['id']}", json={"version": sec["version"], "is_active": False}).status_code == 200
    # Stale version
    assert client.patch(f"/api/v1/users/{second['id']}", json={"version": sec["version"], "full_name": "Z"}).status_code == 409


def test_last_admin_cannot_be_removed_by_another_admin(client, admin, make_user, login_as):
    other = make_user("other.admin@test.example", "ADMIN")
    other_client = login_as(other["email"])
    a = client.get(f"/api/v1/users/{admin['id']}").json()
    # other deactivates admin -> allowed (other remains)
    assert other_client.patch(f"/api/v1/users/{admin['id']}", json={"version": a["version"], "is_active": False}).status_code == 200
    # admin is now signed out; other is the last active admin and cannot deactivate itself
    assert client.get("/api/v1/auth/me").status_code == 401
    o = other_client.get(f"/api/v1/users/{other['id']}").json()
    assert other_client.patch(f"/api/v1/users/{other['id']}", json={"version": o["version"], "is_active": False}).status_code == 409


def test_acting_user_is_recorded(client, world):
    med = create_medicine(client)
    receive(client, med["id"], world["ward"], 10, batch="B1")
    moves = client.get("/api/v1/inventory/movements").json()
    assert moves and all(m["created_by_name"] == "Test Admin" for m in moves)
