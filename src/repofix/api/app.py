"""Local-first API, authenticated SSE, cancellation, retry and explicit PR publishing."""
from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..broker import open_subscriber
from ..config import Settings
from ..domain.models import FINAL_STATUSES, TaskRequest
from ..execution.workspace import PolicyError
from ..integrations.github import GitHub, event_request, validate_signature
from ..services.tasks import TaskService


def public_run(run):
    return {"id": run.id, "repository": run.request.repository, "issue": run.request.issue,
            "status": run.status, "next_node": run.next_node, "created_at": run.created_at,
            "steps": run.steps, "patch_attempts": run.patch_attempts, "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens, "cost": run.cost, "revision": run.revision,
            "error": run.error, "report": run.report, "diff": run.diff,
            "provider_error": run.provider_error, "next_retry_at": run.next_retry_at,
            "diagnosis": run.diagnosis.model_dump() if run.diagnosis else None,
            "plan": run.plans[-1].model_dump() if run.plans else None,
            "context_refs": run.context_refs, "feedback": run.feedback,
            "attempts": [{"number": a.number, "patch_hash": a.patch_hash, "parent_hash": a.parent_hash,
                          "plan_version": a.plan_version, "feedback": a.feedback} for a in run.attempts],
            "verification": {key: {"exit_code": value.exit_code, "passed": value.passed, "failed": value.failed, "skipped": value.skipped} for key, value in run.verification.items()}}


def create_app(settings: Settings | None = None, service: TaskService | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    service = service or TaskService(settings)
    app = FastAPI(title="RepoFix", version="0.1.0")
    app.state.service = service

    def authorize(authorization: str = Header(default="")):
        if settings.api_token and not secrets.compare_digest(authorization, "Bearer " + settings.api_token):
            raise HTTPException(401, "Invalid API token")

    @app.exception_handler(PolicyError)
    async def policy_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "Task not found"}, status_code=404)

    @app.get("/health")
    def health():
        return {"status": "ok", "execution_backend": settings.backend, "live_model_configured": bool(settings.model and settings.api_key)}

    @app.get("/api/repositories", dependencies=[Depends(authorize)])
    def repositories():
        return [{"id": key, "allowed_paths": repo.allowed_paths, "snapshot": repo.snapshot} for key, repo in settings.repositories().items()]

    @app.post("/api/tasks", status_code=202, dependencies=[Depends(authorize)])
    def create(request: TaskRequest):
        return {"id": service.create(request)}

    @app.get("/api/tasks", dependencies=[Depends(authorize)])
    def tasks():
        return [public_run(run) for run in service.store.list()]

    @app.get("/api/tasks/{run_id}", dependencies=[Depends(authorize)])
    def task(run_id: str):
        return public_run(service.store.get(run_id))

    @app.post("/api/tasks/{run_id}/cancel", dependencies=[Depends(authorize)])
    def cancel(run_id: str):
        service.store.cancel(run_id)
        return {"cancel_requested": True}

    @app.post("/api/tasks/{run_id}/resume", dependencies=[Depends(authorize)])
    def resume(run_id: str):
        service.store.get(run_id)
        if not service.store.resume(run_id):
            raise HTTPException(409, "Task must be paused/failed and its provider cooldown must have elapsed")
        return {"queued": True}

    @app.post("/api/tasks/{run_id}/publish", dependencies=[Depends(authorize)])
    def publish(run_id: str):
        return {"url": GitHub(settings.github_token).publish(service.store.get(run_id))}

    @app.get("/api/tasks/{run_id}/events", dependencies=[Depends(authorize)])
    async def events(run_id: str, request: Request, after: int = 0):
        await asyncio.to_thread(service.store.get, run_id)
        try:
            after = max(after, int(request.headers.get("last-event-id", "0")))
        except ValueError:
            raise HTTPException(400, "Invalid event cursor") from None

        subscriber = await open_subscriber(settings, run_id)

        async def stream():
            cursor = after
            try:
                while not await request.is_disconnected():
                    batch = await asyncio.to_thread(service.store.event_list, run_id, cursor)
                    for event in batch:
                        cursor = event["id"]
                        yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                    status = (await asyncio.to_thread(service.store.get, run_id)).status
                    if (status in FINAL_STATUSES or status.startswith("paused_")) and len(batch) < 200:
                        return
                    yield ": heartbeat\n\n"
                    if subscriber is not None:
                        await subscriber.wait(0.7)
                    else:
                        await asyncio.sleep(0.7)
            finally:
                if subscriber is not None:
                    await subscriber.close()
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/github/webhook")
    async def webhook(request: Request):
        body = await request.body()
        if len(body) > 1_000_000:
            raise HTTPException(413, "Webhook too large")
        if not validate_signature(body, request.headers.get("x-hub-signature-256", ""), settings.webhook_secret):
            raise HTTPException(401, "Invalid webhook signature")
        if request.headers.get("x-github-event") != "workflow_run":
            return {"ignored": True}
        payload = json.loads(body)
        task_request = event_request(payload, settings.repositories())
        if task_request is None:
            return {"ignored": True}
        workflow = payload["workflow_run"]
        if settings.github_token:
            task_request.failure_log = GitHub(settings.github_token).failure_logs(payload["repository"]["full_name"], int(workflow["id"]))
        delivery = f"{payload['repository']['full_name']}:{workflow['id']}:{workflow.get('run_attempt', 1)}"
        return {"id": service.create(task_request, delivery=delivery)}

    assets = Path(__file__).resolve().parent.parent / "web"
    app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/")
    def index():
        return FileResponse(assets / "index.html")

    return app
