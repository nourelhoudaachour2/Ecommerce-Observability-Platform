import base64

import pytest

HTML = {"Accept": "text/html"}
ADMIN = "admin@example.com"
PASSWORD = "ChosenPass2"


def sign_in(client, email, password, **extra):
    return client.post("/login", data={"email": email, "password": password, **extra})


def change(client, current, new, confirm=None):
    return client.post("/change-password", data={
        "current": current, "new": new, "confirm": confirm or new
    })


@pytest.fixture
def admin(auth_app):
    client = auth_app.test_client()
    sign_in(client, ADMIN, "FirstPass1")
    change(client, "FirstPass1", PASSWORD)
    return client


def add(admin, role, email=None):
    return admin.post("/api/users", json={
        "email": email or f"{role}@example.com", "name": f"Test {role}",
        "role": role, "password": "TempPass1",
    })


def member(auth_app, admin, role):
    """Ajoute un utilisateur, le connecte et change son mot de passe provisoire."""
    assert add(admin, role).status_code == 201
    client = auth_app.test_client()
    sign_in(client, f"{role}@example.com", "TempPass1")
    change(client, "TempPass1", PASSWORD)
    return client


def test_page_redirects_to_login(auth_app):
    response = auth_app.test_client().get("/log-explorer", headers=HTML)
    assert response.status_code == 302
    assert response.location == "/login?next=/log-explorer"


def test_api_requires_login(auth_app):
    client = auth_app.test_client()
    assert client.get("/stats").status_code == 401
    assert client.post("/upload").status_code == 401
    assert client.get("/apidocs/").status_code == 401


def test_health_stays_public(auth_app):
    assert auth_app.test_client().get("/health").status_code in (200, 503)


def test_wrong_password_and_unknown_email_look_the_same(auth_app):
    client = auth_app.test_client()
    client.get("/login")
    wrong = sign_in(client, ADMIN, "WrongPass1")
    unknown = sign_in(client, "nobody@example.com", "WrongPass1")
    assert wrong.status_code == unknown.status_code == 401
    assert b"Incorrect email or password" in wrong.data
    assert b"Incorrect email or password" in unknown.data


def test_login_is_locked_after_five_failures(auth_app):
    client = auth_app.test_client()
    client.get("/login")
    for _ in range(5):
        sign_in(client, ADMIN, "WrongPass1")
    response = sign_in(client, ADMIN, "FirstPass1")
    assert response.status_code == 401
    assert b"Too many attempts" in response.data


def test_temporary_password_must_be_changed(auth_app):
    client = auth_app.test_client()
    assert sign_in(client, ADMIN, "FirstPass1").location == "/change-password"
    assert client.get("/dashboard", headers=HTML).location == "/change-password"
    assert client.get("/files").status_code == 403

    assert change(client, "bad", PASSWORD).status_code == 400
    assert change(client, "FirstPass1", "short1").status_code == 400
    assert change(client, "FirstPass1", PASSWORD, "Different3").status_code == 400
    assert change(client, "FirstPass1", "FirstPass1").status_code == 400
    assert change(client, "FirstPass1", PASSWORD).location == "/dashboard"
    assert client.get("/dashboard", headers=HTML).status_code == 200


def test_next_never_leaves_the_site(auth_app, admin):
    for target in ("https://evil.example", "//evil.example", "/\\evil.example"):
        response = auth_app.test_client().post(
            "/login", query_string={"next": target},
            data={"email": ADMIN, "password": PASSWORD},
        )
        assert response.location == "/dashboard", target


def test_logout_closes_the_session(admin):
    assert admin.post("/logout").location == "/login"
    assert admin.get("/files").status_code == 401


def test_remember_me_sets_a_lasting_cookie(auth_app, admin):
    short = sign_in(auth_app.test_client(), ADMIN, PASSWORD)
    long = sign_in(auth_app.test_client(), ADMIN, PASSWORD, remember="on")
    assert "Expires" not in short.headers["Set-Cookie"]
    assert "Expires" in long.headers["Set-Cookie"]


def test_admin_manages_users(auth_app, admin):
    assert add(admin, "analyst").status_code == 201
    assert add(admin, "analyst", "ANALYST@example.com").status_code == 409
    listing = admin.get("/api/users").json["users"]
    assert [u["role"] for u in listing] == ["admin", "analyst"]
    assert "password_hash" not in listing[1]

    path = f"/api/users/{listing[1]['id']}"
    assert admin.patch(path, json={"role": "viewer"}).json["role"] == "viewer"
    assert admin.patch(path, json={"role": "boss"}).status_code == 400
    assert admin.delete(path).status_code == 204
    assert admin.delete(path).status_code == 404


@pytest.mark.parametrize("changes", [
    {"email": "not-an-email"}, {"name": ""}, {"role": "boss"}, {"password": "short"},
])
def test_invalid_user_is_refused(admin, changes):
    data = {"email": "x@example.com", "name": "Test", "role": "viewer", "password": "TempPass1"}
    assert admin.post("/api/users", json={**data, **changes}).status_code == 400


def test_admin_cannot_lock_himself_out(admin):
    me = admin.get("/api/users").json["users"][0]["id"]
    assert admin.patch(f"/api/users/{me}", json={"role": "viewer"}).status_code == 400
    assert admin.patch(f"/api/users/{me}", json={"active": False}).status_code == 400
    assert admin.delete(f"/api/users/{me}").status_code == 400


def test_viewer_is_read_only(auth_app, admin):
    viewer = member(auth_app, admin, "viewer")
    assert viewer.get("/files").status_code == 200
    assert viewer.get("/dashboard", headers=HTML).status_code == 200
    assert viewer.post("/logs/search", json=[]).status_code == 400  # autorise, donnees invalides
    for method, path in (
        ("post", "/upload"), ("post", "/simulator/batch"), ("post", "/alerts"),
        ("delete", "/files/x"), ("post", "/alerts/evaluate"), ("get", "/api/users"),
    ):
        assert getattr(viewer, method)(path).status_code == 403, path
    assert viewer.get("/users", headers=HTML).location == "/dashboard"


def test_analyst_operates_but_does_not_manage_users(auth_app, admin):
    analyst = member(auth_app, admin, "analyst")
    assert analyst.post("/upload").status_code == 400  # autorise, fichier manquant
    assert analyst.post("/alerts", json={"name": "Rule", "condition": {"level": "ERROR"}}).status_code == 201
    assert analyst.get("/api/users").status_code == 403
    assert add(analyst, "admin").status_code == 403


def test_disabled_or_reset_user_is_signed_out(auth_app, admin):
    viewer = member(auth_app, admin, "viewer")
    path = f"/api/users/{admin.get('/api/users').json['users'][1]['id']}"

    admin.patch(path, json={"active": False})
    assert viewer.get("/files").status_code == 401
    admin.patch(path, json={"active": True})
    assert viewer.get("/files").status_code == 200
    admin.patch(path, json={"password": "ResetPass3"})
    assert viewer.get("/files").status_code == 401


def test_menu_follows_the_role(auth_app, admin):
    assert b'href="/users"' in admin.get("/dashboard", headers=HTML).data
    viewer = member(auth_app, admin, "viewer")
    page = viewer.get("/dashboard", headers=HTML).data
    assert b'href="/users"' not in page
    assert b"Test viewer" in page


def test_basic_auth_for_scripts(auth_app, admin):
    def header(password):
        token = base64.b64encode(f"{ADMIN}:{password}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    client = auth_app.test_client()
    assert client.get("/alerts", headers=header(PASSWORD)).status_code == 200
    assert client.get("/alerts", headers=header("nope")).status_code == 401
