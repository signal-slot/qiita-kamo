import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.fernet import Fernet
from starlette.testclient import TestClient
from server import Config, SCOPES, make_app

A = "a" * 20
B = "b" * 20
STAMP = "2026-01-01T00:00:00Z"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
ORIGIN = "https://mcp.example.com"
RESOURCE = ORIGIN + "/mcp"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"


class Tests(unittest.TestCase):
    prefix = ""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config("example-team.qiita.com", ORIGIN + self.prefix, "qiita-app", "qiita-secret", "chatgpt",
                          "client-secret-" + "0"*32, REDIRECT, Fernet.generate_key().decode(),
                          str(Path(self.tmp.name) / "data.sqlite3"))
        self.resource = self.cfg.resource
        self.calls = []
        self.items = {
            A: self.item(A, "alice", "private-group"),
            B: self.item(B, "bob", None),
        }
        self.ctx = TestClient(make_app(self.cfg, httpx.MockTransport(self.upstream)), base_url=ORIGIN,
                              follow_redirects=False)
        self.client = self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        self.tmp.cleanup()

    def item(self, ident, user, group):
        return {"id": ident, "title": user + " note", "body": "markdown", "user": {"id": user},
                "url": f"https://{self.cfg.domain}/{user}/items/{ident}", "updated_at": STAMP,
                "group": {"url_name": group} if group else None, "coediting": False, "slide": False}

    def upstream(self, request):
        self.assertEqual(request.url.host, self.cfg.domain)
        path, method = request.url.path.removeprefix("/api/v2/"), request.method
        payload = json.loads(request.content) if request.content else None
        if path == "team_access_tokens":
            self.assertEqual(payload["client_id"], self.cfg.qiita_client_id)
            user = {"1"*40: "alice", "2"*40: "bob"}.get(payload["code"])
            return httpx.Response(201, json={"token": user + "-upstream", "scopes": SCOPES})
        user = request.headers.get("authorization", "").removeprefix("Bearer ").removesuffix("-upstream")
        self.assertIn(user, ("alice", "bob"))
        self.calls.append((user, method, path, payload))
        if path == "authenticated_user":
            return httpx.Response(200, json={"id": user})
        if path == "items" and method == "GET":
            return httpx.Response(200, json=[i for i in self.items.values() if i["user"]["id"] == user])
        if path == "items" and method == "POST":
            i = self.item("c"*20, user, payload["group_url_name"])
            i["title"], i["body"] = payload["title"], payload["body"]
            return httpx.Response(201, json=i)
        if path.startswith("items/"):
            i = self.items[path.split("/")[1]]
            if i["user"]["id"] != user and i["group"]:
                return httpx.Response(404)
            if method == "PATCH":
                self.assertEqual(i["user"]["id"], user)
                self.assertEqual(payload["group_url_name"], (i["group"] or {}).get("url_name"))
                return httpx.Response(200, json=i | {"title": payload["title"], "body": payload["body"]})
            return httpx.Response(200, json=i)
        return httpx.Response(404)

    def authorize(self, code="1"*40, *, resource=None):
        r = self.client.get(self.cfg.auth_path("/authorize"), params={
            "client_id": self.cfg.mcp_client_id, "redirect_uri": REDIRECT,
            "response_type": "code", "scope": " ".join(SCOPES), "state": "client-state",
            "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": resource or self.resource,
        })
        self.assertEqual(r.status_code, 302, r.text)
        start = r.headers["location"]
        flow = parse_qs(urlsplit(start).query)["flow"][0]
        r = self.client.get(start)
        self.assertEqual(r.status_code, 200)
        r = self.client.post(self.cfg.auth_path("/link"), data={"flow": flow})
        self.assertEqual(r.status_code, 303)
        q = parse_qs(urlsplit(r.headers["location"]).query)
        self.assertEqual(q["state"], [flow])
        self.assertEqual(urlsplit(r.headers["location"]).hostname, self.cfg.domain)
        r = self.client.get(self.cfg.callback_path, params={"state": flow, "code": code})
        self.assertEqual(r.status_code, 302, r.text)
        q = parse_qs(urlsplit(r.headers["location"]).query)
        self.assertEqual(q["state"], ["client-state"])
        self.assertNotEqual(q["code"][0], code)
        # Consumed state can't be replayed.
        self.assertEqual(self.client.get(self.cfg.callback_path, params={"state": flow, "code": code}).status_code, 400)
        return q["code"][0]

    def token(self, code, **overrides):
        data = {"grant_type": "authorization_code", "code": code, "client_id": self.cfg.mcp_client_id,
                "client_secret": self.cfg.mcp_client_secret, "redirect_uri": REDIRECT,
                "code_verifier": VERIFIER, "resource": self.resource} | overrides
        return self.client.post(self.cfg.auth_path("/token"), data=data)

    def login(self, code="1"*40):
        c = self.authorize(code)
        r = self.token(c)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def rpc(self, method, token=None, params=None):
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if token:
            headers["Authorization"] = "Bearer " + token
        return self.client.post(self.cfg.resource_path, headers=headers,
                                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    def tool(self, token, name, **arguments):
        r = self.rpc("tools/call", token, {"name": name, "arguments": arguments})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["result"]

    def result(self, token, name, **kwargs):
        r = self.tool(token, name, **kwargs)
        self.assertFalse(r.get("isError"), r)
        return r["structuredContent"]

    def test_discovery_and_anonymous(self):
        response = self.rpc("tools/list")
        self.assertEqual(response.status_code, 401)
        self.assertIn("resource_metadata", response.headers["www-authenticate"])
        md = self.client.get("/.well-known/oauth-protected-resource" + self.cfg.resource_path).json()
        self.assertEqual(md["resource"], self.resource)
        issuer = self.client.get("/.well-known/oauth-authorization-server" + self.cfg.prefix).json()
        self.assertIn("S256", issuer["code_challenge_methods_supported"])
        self.assertEqual(issuer["authorization_endpoint"], self.cfg.issuer + "/authorize")
        self.assertEqual(issuer["token_endpoint"], self.cfg.issuer + "/token")
        self.assertEqual(issuer["revocation_endpoint"], self.cfg.issuer + "/revoke")
        self.assertEqual(md["authorization_servers"], [issuer["issuer"]])
        if self.prefix:
            for path in ("/mcp", "/authorize", "/token", "/revoke", "/link",
                         "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp"):
                self.assertEqual(self.client.get(path).status_code, 404, path)
        self.assertEqual(self.client.get("/register").status_code, 404)

    def test_pkce_resource_and_replay(self):
        code = self.authorize()
        self.assertEqual(self.token(code, resource="https://evil.example/mcp").status_code, 400)
        self.assertEqual(self.token(code, code_verifier="z"*64).status_code, 400)
        self.assertEqual(self.token(code, client_secret="wrong").status_code, 401)
        self.assertEqual(self.token(code).status_code, 200)
        self.assertEqual(self.token(code).status_code, 400)

    def test_cookie_and_team_restrictions(self):
        r = self.client.get(self.cfg.auth_path("/authorize"), params={
            "client_id": self.cfg.mcp_client_id, "redirect_uri": REDIRECT,
            "response_type": "code", "scope": " ".join(SCOPES), "state": "client-state",
            "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": self.resource,
        })
        flow = parse_qs(urlsplit(r.headers["location"]).query)["flow"][0]
        self.assertEqual(self.client.get(r.headers["location"]).status_code, 200)
        self.client.cookies.clear()
        self.assertEqual(self.client.post(self.cfg.auth_path("/link"), data={"flow": flow}).status_code, 400)
        self.assertEqual(self.client.get(self.cfg.callback_path,
            params={"state": flow, "code": "1"*40}).status_code, 400)
        from dataclasses import replace
        with self.assertRaises(ValueError):
            replace(self.cfg, domain="qiita.com")
        with self.assertRaises(ValueError):
            replace(self.cfg, domain="example-team.qiita.com.evil.test")

    def test_redirect_rejected(self):
        r = self.client.get(self.cfg.auth_path("/authorize"), params={
            "client_id": self.cfg.mcp_client_id, "redirect_uri": "https://evil.example/oauth",
            "response_type": "code", "scope": " ".join(SCOPES), "code_challenge": CHALLENGE,
            "code_challenge_method": "S256", "resource": self.resource})
        self.assertEqual(r.status_code, 400)

    def test_individual_accounts_and_posts(self):
        alice = self.login()["access_token"]
        bob = self.login("2"*40)["access_token"]
        self.assertEqual(self.result(alice, "whoami")["user_id"], "alice")
        self.assertEqual(self.result(bob, "whoami")["user_id"], "bob")
        self.assertEqual(self.result(alice, "search", query="test")["results"][0]["id"], A)
        self.assertEqual(self.result(bob, "fetch", id=B)["text"], "markdown")
        self.assertTrue(self.tool(bob, "fetch", id=A)["isError"])
        self.assertTrue(self.tool(bob, "fetch", id="../authenticated_user")["isError"])
        params = dict(title="test", body="body", tags=["Qt"], group_url_name=None)
        self.assertTrue(self.tool(bob, "post_article", confirmed_author="alice", **params)["isError"])
        self.assertEqual(self.result(bob, "post_article", confirmed_author="bob", **params)["author"], "bob")
        self.assertEqual(self.result(alice, "post_article", confirmed_author="alice", **params)["author"], "alice")
        self.assertEqual([c[0] for c in self.calls if c[1] == "POST"], ["bob", "alice"])
        # Private data and upstream tokens are not written in plaintext.
        blob = Path(self.cfg.db_file).read_bytes()
        self.assertNotIn(b"alice-upstream", blob)
        self.assertNotIn(alice.encode(), blob)

    def test_update_and_audience(self):
        alice = self.login()["access_token"]
        params = dict(title="changed", body="new", tags=["Qt"], confirmed_author="alice")
        self.assertTrue(self.tool(alice, "update_article", id=B, expected_updated_at=STAMP, **params)["isError"])
        self.assertTrue(self.tool(alice, "update_article", id=A, expected_updated_at="stale", **params)["isError"])
        self.assertEqual(self.result(alice, "update_article", id=A, expected_updated_at=STAMP, **params)["group"], "private-group")
        patches = [c for c in self.calls if c[1] == "PATCH"]
        self.assertEqual(len(patches), 1)
        self.assertEqual(patches[0][3]["group_url_name"], "private-group")

    def test_refresh_and_revoke(self):
        t = self.login()
        data = {"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                "client_id": self.cfg.mcp_client_id, "client_secret": self.cfg.mcp_client_secret,
                "resource": self.resource}
        r = self.client.post(self.cfg.auth_path("/token"), data=data)
        self.assertEqual(r.status_code, 200, r.text)
        rotated = r.json()
        self.assertEqual(self.client.post(self.cfg.auth_path("/token"), data=data).status_code, 400)
        self.assertEqual(self.rpc("tools/list", t["access_token"]).status_code, 401)
        self.assertEqual(self.result(rotated["access_token"], "whoami")["user_id"], "alice")
        r = self.client.post(self.cfg.auth_path("/revoke"), data={"token": rotated["refresh_token"],
            "client_id": self.cfg.mcp_client_id, "client_secret": self.cfg.mcp_client_secret})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.rpc("tools/list", rotated["access_token"]).status_code, 401)

class PrefixedTests(Tests):
    prefix = "/qiita"

    def test_resource_is_exact_endpoint(self):
        self.assertEqual(self.cfg.resource, ORIGIN + "/qiita")
        self.assertEqual(self.cfg.issuer, ORIGIN + "/qiita")
        self.assertEqual(self.cfg.callback_path, "/qiita/oauth/callback")
        token = self.login()["access_token"]
        self.assertEqual(self.result(token, "whoami")["user_id"], "alice")


if __name__ == "__main__":
    unittest.main()
