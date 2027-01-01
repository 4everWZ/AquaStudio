"""Real original bytes in an isolated authenticated draft; no platform sends or model calls."""
import base64
import hashlib
import json
import time
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.support.dynamic_originals import draft, picture
from tests.support.fake_bilibili import ControlledPlatform
from tuber_studio.app import create_app
from tuber_studio.operations.channels.attachments.attachments import image_scope
from tuber_studio.operations.channels.attachments.images import scope_key

BASE = "/api/v1/operations/dynamics/posts"
PROMOTE = "/api/v1/persona/memes/promote-generated"


def generated_fixture(rt, row, content, *, channel=None, status="ready", sha256=None):
    scope = image_scope("dynamics", row)
    if channel:
        scope["channel"] = channel
    bound = scope_key(scope)
    artifact, job = uuid4().hex, uuid4().hex
    sha = sha256 or hashlib.sha256(content).hexdigest()
    with rt.store.db as db:
        db.execute("INSERT INTO operation_image_jobs(job_id,scope,request_key,material,status,brief,"
                   "artifact_id,endpoint,created) VALUES(?,?,?,?,?,?,?,?,?)",
                   (job, bound, uuid4().hex, "{}", status, '{"prompt":"private prompt sentinel"}',
                    artifact, "fixture-backend", time.time()))
        db.execute("INSERT INTO operation_image_artifacts(artifact_id,scope,job_id,sha256,content,"
                   "model,revision,variant,reference_sha256,width,height) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (artifact, bound, job, sha, content, "fixture-model", "revision", "q", "ref", 120, 140))
        db.execute("INSERT INTO operation_image_references VALUES(?,?,?,?,?,?)",
                   (job, "q", row["character_version"], "fixture", "reference", "ref"))
        db.execute("UPDATE dynamic_posts SET image_ref=?,presentation=? WHERE id=?",
                   (json.dumps({"artifact_id": artifact, "sha256": sha}), '{"image_choice":"manual"}', row["id"]))
    return artifact


def test_actual_original_upload_is_scoped_to_review_and_not_gallery(settings, monkeypatch):
    app = create_app(settings, adapter=ControlledPlatform())
    rt, service = app.state.runtime, app.state.dynamics
    with TestClient(app) as client:
        client.post("/api/v1/system/auth/login", json={"token": settings.admin_token}).raise_for_status()
        account = ["100"]
        monkeypatch.setattr(rt.account, "display_account_id", lambda: account[0])
        rt.store.set("illustration_policy", {"use_memes": False, "generate_images": False})
        post_id, other_id = draft(rt), draft(rt, "另一稿")
        row = service._post(post_id)
        original = picture()
        path = f"{BASE}/{post_id}/original-image"
        payload = {"review_key": row["review_key"], "content_base64": base64.b64encode(original).decode()}
        count = rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"]
        result = client.post(path, json=payload)
        assert result.status_code == 200, result.text
        attached = result.json()
        ref = attached["illustration"]
        assert attached["status"] == "pending_review" and attached["meme_id"] is None
        assert attached["review_key"] != row["review_key"] and service._post(post_id)["illustration"] == ref
        image_path = f"/api/v1/operations/illustrations/dynamics/{post_id}/{ref['artifact_id']}"
        preview = client.get(image_path)
        assert preview.status_code == 200 and preview.content == original
        assert preview.headers["content-type"] == "image/png"
        assert service._publication_images(service._post(post_id))[0]["content"] == original
        assert client.get(f"/api/v1/operations/illustrations/dynamics/{other_id}/{ref['artifact_id']}").status_code == 404
        assert client.post(path, json=payload).status_code == 400
        assert client.post(PROMOTE, json={
            "post_id":post_id,"review_key":attached["review_key"],"artifact_id":ref["artifact_id"],
            "license":{"name":"fixture attach only"},"usage_scope":"all_channels","auto_tag":False,
        }).status_code == 400
        assert client.post(f"{BASE}/{post_id}/review",
                           json={"action":"approve", "review_key":row["review_key"]}).status_code == 400
        client.post(f"{BASE}/{post_id}/review",
                    json={"action":"approve", "review_key":attached["review_key"]}).raise_for_status()
        approved = service._post(post_id)
        second = picture("JPEG", "green")
        overwrite = {"review_key":approved["review_key"], "content_base64":base64.b64encode(second).decode()}
        account[0] = "101"
        assert client.post(path, json=overwrite).status_code == 400
        assert client.get(image_path).status_code == 404
        account[0] = "100"
        replaced = client.post(path,json=overwrite)
        assert replaced.status_code == 200, replaced.text
        current = replaced.json()
        assert current["status"] == "pending_review" and current["illustration"] != ref
        assert service._publication_images(service._post(post_id))[0]["content"] == second
        preview2 = client.get(f"/api/v1/operations/illustrations/dynamics/{post_id}/{current['illustration']['artifact_id']}")
        assert preview2.content == second and preview2.headers["content-type"] == "image/jpeg"
        assert client.get(image_path).status_code == 404
        assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == count
        assert not rt.store.all("SELECT * FROM meme_usage_log")
        client.post(f"{BASE}/{post_id}/review",json={"action":"edit","meme_id":None,
                    "review_key":current["review_key"]}).raise_for_status()
        assert not service._post(post_id)["illustration"]
        assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == count


def test_promotion_demands_actual_public_original_and_explicit_gallery_grant(settings, monkeypatch):
    app = create_app(settings, adapter=ControlledPlatform())
    rt, service = app.state.runtime, app.state.dynamics
    with TestClient(app) as client:
        client.post("/api/v1/system/auth/login", json={"token": settings.admin_token}).raise_for_status()
        account = ["100"]
        monkeypatch.setattr(rt.account, "display_account_id", lambda: account[0])
        count = rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"]
        png = picture()
        for channel, status, sha in [("social","ready",None),("direct_message","ready",None),
                                     (None,"failed",None),(None,"ready","0"*64)]:
            post_id = draft(rt)
            artifact = generated_fixture(rt, service._post(post_id), png, channel=channel,status=status,sha256=sha)
            body = {"post_id":post_id,"review_key":service._post(post_id)["review_key"],"artifact_id":artifact,
                    "license":{"name":"fixture explicit permission"},"usage_scope":"interaction_only","auto_tag":False}
            assert client.post(PROMOTE,json=body).status_code >= 400
            assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == count
        post_id = draft(rt)
        artifact = generated_fixture(rt, service._post(post_id), png)
        body = {"post_id":post_id,"review_key":service._post(post_id)["review_key"],"artifact_id":artifact,
                "license":{"name":"fixture explicit permission"},"usage_scope":"interaction_only","auto_tag":False,
                "title":"原生画稿","usage_triggers":["画画"]}
        assert client.post(PROMOTE,json={"artifact_id":artifact}).status_code == 422
        account[0] = "101"
        assert client.post(PROMOTE,json=body).status_code == 400
        account[0] = "100"
        assert client.post(PROMOTE,json=body | {"review_key":"0"*64}).status_code == 400
        result = client.post(PROMOTE,json=body)
        assert result.status_code == 200, result.text
        assert result.json()["promoted"]
        asset = result.json()["asset"]
        assert asset["source"]["kind"] == "generated" and asset["source"]["author"] == "fixture-model"
        assert asset["license"]["name"] == body["license"]["name"]
        assert asset["access"]["tier"] == "owner" and asset["access"]["max_scope"] == "interaction_only"
        assert "private prompt sentinel" not in json.dumps(asset, ensure_ascii=False)
        assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == count + 1
        again = client.post(PROMOTE,json=body | {"usage_scope":"all_channels"})
        assert again.status_code == 200 and again.json()["duplicate"]
        assert rt.store.one("SELECT COUNT(*) AS n FROM meme_assets")["n"] == count + 1
