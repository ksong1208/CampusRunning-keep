"""Offline login checks. No real credentials, devices or sport logs."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from src.uploaders.keep import service
from src.uploaders.keep.client import KeepClient
from web import routes

ORIGIN = {"Origin": "http://localhost"}
FORM = {"mobile": "13800000000", "password": "example-pass"}
HEADERS = {"Authorization": "Bearer test-only", "x-user-id": "uid", "x-is-guest": "N"}


@pytest.fixture
def app(monkeypatch, tmp_path):
    app = routes.create_app()
    app.testing = True
    monkeypatch.setattr(routes, "_generation_jobs", {"job": [SimpleNamespace(filepath=__file__)]})
    monkeypatch.setattr(KeepClient, "_data_dir", staticmethod(lambda: str(tmp_path)))
    return app


def test_password_login_uses_only_new_account(app, tmp_path, monkeypatch):
    monkeypatch.setenv("KEEP_TOKEN", "different-account")
    with (patch("requests.Session.post") as post, patch("requests.Session.request") as request,
          patch.object(KeepClient, "_load_real_headers", side_effect=AssertionError)):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"ok": True, "data": {"token": "test-only", "user": {"id": "uid"}}}
        request.return_value.json.return_value = {"ok": True, "data": {"records": []}}
        response = app.test_client().post("/api/keep/login", json=FORM, headers=ORIGIN)
        assert response.status_code == 200 and response.json["account"] == "138****0000"
        assert response.headers["Cache-Control"] == "no-store"
        assert set(response.json) == {"login_id", "account"}
        assert not any(value in response.text for value in (*FORM.values(), "test-only", "different-account"))
        assert post.call_args.args[0] == "https://api.gotokeep.com/v1.1/users/login"
        assert post.call_args.kwargs["data"] == FORM
        assert post.call_args.kwargs["allow_redirects"] is False
        assert request.call_args.args[0] == "GET"
        assert request.call_args.kwargs["headers"]["Authorization"] == HEADERS["Authorization"]
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("payload", [
    None, {"ok": True, "data": {}}, {"ok": False, "text": FORM["password"]},
    {"ok": True, "errorCode": 1, "data": {"token": "test-only", "userId": "uid"}},
    {"ok": True, "data": {"token": "bad\nvalue", "userId": "uid"}},
])
def test_invalid_response_cannot_reuse_cached_account(app, payload):
    with patch.object(KeepClient, "login_form", return_value=payload), patch.object(service, "verify") as verify:
        res = app.test_client().post("/api/keep/login", json=FORM, headers=ORIGIN)
        assert res.status_code == 400 and "login_id" not in res.json
        assert FORM["password"] not in res.text
        verify.assert_not_called()


def test_only_loopback_same_origin_json_allowed(app):
    client = app.test_client()
    with patch.object(KeepClient, "login_form") as login:
        for options in [dict(headers={}), dict(headers={"Origin": "https://other.example"}),
                        dict(headers=ORIGIN, environ_base={"REMOTE_ADDR": "192.0.2.1"}),
                        dict(base_url="http://other.example", headers={"Origin": "http://other.example"})]:
            assert client.post("/api/keep/login", json=FORM, **options).status_code == 403
        assert client.post("/api/keep/login", data=FORM, headers=ORIGIN).status_code == 403
        assert client.post("/api/keep/login", json={"mobile": 1}, headers=ORIGIN).status_code == 400
        assert "keep-login-form" not in client.get("/", base_url="http://192.0.2.2").text
        login.assert_not_called()


def test_password_upload_is_scoped_and_logout_never_falls_back(app, monkeypatch):
    client = app.test_client()
    upload = Mock(return_value=service.UploadBatch())
    monkeypatch.setattr(service, "upload_files", upload)
    monkeypatch.setattr(service, "login_password", lambda *_: HEADERS)
    handle = client.post("/api/keep/login", json=FORM, headers=ORIGIN).json["login_id"]
    headers = {**ORIGIN, "X-Keep-Session": handle}
    body = {"password_login": True, "job_id": "job"}
    assert client.post("/api/keep/upload", json={"password_login": True}, headers=headers).status_code == 400
    assert client.post("/api/keep/upload", json=body, headers=ORIGIN).status_code == 401
    assert client.post("/api/keep/upload", json=body, headers=headers).status_code == 200
    assert upload.call_args.kwargs["headers"] == HEADERS
    assert client.post("/api/keep/logout", headers=headers, json={}).status_code == 200
    assert client.post("/api/keep/upload", json=body, headers=headers).status_code == 401
    upload.assert_called_once()
    assert client.post("/api/keep/upload", json={}).status_code == 200
    assert upload.call_args.kwargs["headers"] is None


def test_expired_handle_never_uploads(app):
    with patch("web.keep_login.monotonic", return_value=100):
        handle = app.extensions["keep_logins"].add(HEADERS)
    with patch("web.keep_login.monotonic", return_value=1000), patch.object(service, "upload_files") as upload:
        res = app.test_client().post("/api/keep/upload", json={"password_login": True},
                                    headers={**ORIGIN, "X-Keep-Session": handle})
        assert res.status_code == 401
        upload.assert_not_called()


def test_login_network_error_is_redacted(app, caplog):
    with patch.object(KeepClient, "login_form", side_effect=RuntimeError(str(FORM))):
        res = app.test_client().post("/api/keep/login", json=FORM, headers=ORIGIN)
        assert res.status_code == 400
        assert not any(value in res.text + caplog.text for value in FORM.values())


def test_cli_check_only(capsys):
    from main import upload_to_keep
    with (patch("builtins.input", return_value=FORM["mobile"]),
          patch("getpass.getpass", return_value=FORM["password"]),
          patch.object(service, "login_password", return_value=HEADERS) as login,
          patch.object(service, "upload_files") as upload):
        upload_to_keep(SimpleNamespace(login=True, check=True))
        login.assert_called_once_with(FORM["mobile"], FORM["password"])
        upload.assert_not_called()
        out = capsys.readouterr().out
        assert "已验证" in out
        assert not any(value in out for value in (*FORM.values(), "test-only"))


def test_cli_fails_closed_without_hidden_input(capsys):
    from getpass import GetPassWarning
    from main import upload_to_keep
    with (patch("builtins.input", return_value=FORM["mobile"]),
          patch("getpass.getpass", side_effect=GetPassWarning()),
          patch.object(service, "login_password") as login):
        assert upload_to_keep(SimpleNamespace(login=True)) == 1
        login.assert_not_called()
        assert "隐藏密码" in capsys.readouterr().out


def test_failed_verification_never_publishes_session(app):
    with (patch.object(KeepClient, "login_form", return_value={
            "ok": True, "data": {"accessToken": "new-token", "userId": "new-user"}}),
          patch.object(service, "verify", return_value=(False, "new-token")),
          patch.object(app.extensions["keep_logins"], "add") as add):
        response = app.test_client().post("/api/keep/login", json=FORM, headers=ORIGIN)
        assert response.status_code == 400 and "new-token" not in response.text
        add.assert_not_called()


def test_two_tabs_choose_distinct_accounts_and_logout_independently(app):
    client = app.test_client()
    store = app.extensions["keep_logins"]
    other = {"Authorization": "Bearer second", "x-user-id": "other"}
    a, b = store.add(HEADERS), store.add(other)
    assert a != b
    routes._generation_jobs["newer"] = [SimpleNamespace(filepath=routes.__file__)]
    with patch.object(service, "upload_files", return_value=service.UploadBatch()) as upload:
        for sid, expected, job, path in [(a, HEADERS, "job", __file__), (b, other, "newer", routes.__file__)]:
            h = {**ORIGIN, "X-Keep-Session": sid}
            assert client.post("/api/keep/upload", headers=h, json={"job_id": job}).status_code == 200
            assert upload.call_args.kwargs["headers"] == expected
            assert upload.call_args.args[0] == [path]
            client.post("/api/keep/logout", headers=h, json={})
            assert store.get(sid) is None
