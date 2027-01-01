"""Scoped originals for one draft, independent of the reusable gallery."""
import hashlib
import time
from uuid import uuid4

from ....core.store import dump
from ....persona.assets.meme_inspection import ImageInspector


class DraftArtifacts:
    def __init__(self, images, scope_type):
        self.images, self.store, self.scope_type = images, images.store, scope_type
        self.inspector = ImageInspector()

    def _key(self, scope):
        return self.scope_type.model_validate(scope).model_dump_json()

    async def inspect(self, content):
        return await self.inspector.inspect(content)

    def save(self, db, scope, content, info):
        """Called only within the owning draft transaction, after its owner check."""
        bound = self._key(scope)
        job, artifact = uuid4().hex, uuid4().hex
        digest = hashlib.sha256(content).hexdigest()
        now = time.time()
        db.execute(
            "INSERT INTO operation_image_jobs(job_id,scope,request_key,material,status,brief,endpoint,"
            "artifact_id,created,finished_at) VALUES(?,?,?,?,'ready',?,'owner_upload',?,?,?)",
            (job, bound, "owner_upload:" + artifact, dump({}), dump({"kind": "scene"}), artifact, now, now),
        )
        db.execute(
            "INSERT INTO operation_image_artifacts(artifact_id,scope,job_id,sha256,content,model,revision,"
            "variant,reference_sha256,width,height,mime_type) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (artifact, bound, job, digest, content, "", "", "", "", info["width"], info["height"], info["mime_type"]),
        )
        return {"artifact_id": artifact, "sha256": digest}

    def generated(self, scope, artifact_id, sha256, version):
        """Verify the already bound public generated original; no discovery by naked artifact ID."""
        authorized_scope = self.scope_type.model_validate(scope)
        if authorized_scope.channel not in {"dynamic", "comment"}:
            raise ValueError("私聊原画需经原会话取回并单独登记用途，不能直接转共享图库")
        item = self.images.read(authorized_scope, artifact_id)
        job = self.store.one(
            "SELECT status,endpoint FROM operation_image_jobs WHERE scope=? AND job_id=? AND artifact_id=?",
            (self._key(authorized_scope), item["job_id"], artifact_id),
        )
        if (not job or job["status"] != "ready" or job["endpoint"] == "owner_upload"
                or item["character_version"] != version or not item["model"]
                or hashlib.sha256(item["content"]).hexdigest() != sha256 or item["sha256"] != sha256):
            raise ValueError("生成工件或所属原稿的授权已变化")
        return item
