"""SQLite/PostgreSQL storage with fenced worker leases and atomic node checkpoints."""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import Boolean, Column, Float, Integer, MetaData, String, Table, Text, create_engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from ..domain.models import FINAL_STATUSES, Run, now


class LeaseLost(RuntimeError):
    pass


class Store:
    def __init__(self, url: str, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        url = url or f"sqlite:///{(data_dir / 'repofix.db').as_posix()}"
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 20}} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, **kwargs)
        meta = MetaData()
        self.runs = Table("repofix_runs", meta,
            Column("id", String(64), primary_key=True), Column("payload", Text, nullable=False),
            Column("status", String(40), nullable=False), Column("lease_owner", String(64)),
            Column("lease_until", Float, nullable=False, default=0),
            Column("cancelled", Boolean, nullable=False, default=False), Column("created", Float))
        self.events = Table("repofix_events", meta,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("run_id", String(64), index=True), Column("kind", String(80)),
            Column("payload", Text), Column("created", Float))
        self.deliveries = Table("repofix_deliveries", meta,
            Column("key", String(250), primary_key=True), Column("run_id", String(64)))
        meta.create_all(self.engine)

    def create(self, run: Run, delivery: str | None = None) -> str:
        with self.engine.begin() as connection:
            if delivery:
                prior = connection.execute(select(self.deliveries.c.run_id).where(self.deliveries.c.key == delivery)).scalar()
                if prior:
                    return prior
                try:
                    with connection.begin_nested():
                        connection.execute(insert(self.deliveries).values(key=delivery, run_id=run.id))
                except IntegrityError:
                    return connection.execute(select(self.deliveries.c.run_id).where(self.deliveries.c.key == delivery)).scalar_one()
            connection.execute(insert(self.runs).values(id=run.id, payload=run.model_dump_json(), status="queued", lease_until=0, cancelled=False, created=run.created_at))
        return run.id

    def get(self, run_id: str) -> Run:
        with self.engine.connect() as connection:
            row = connection.execute(select(self.runs.c.payload, self.runs.c.status).where(self.runs.c.id == run_id)).first()
        if row is None:
            raise KeyError(run_id)
        run = Run.model_validate_json(row.payload)
        run.status = row.status
        return run

    def list(self, limit: int = 50) -> list[Run]:
        with self.engine.connect() as connection:
            rows = connection.execute(select(self.runs.c.payload, self.runs.c.status).order_by(self.runs.c.created.desc()).limit(limit))
            result = []
            for row in rows:
                run = Run.model_validate_json(row.payload)
                run.status = row.status
                result.append(run)
            return result

    def claim(self, owner: str, seconds: int, run_id: str | None = None) -> Run | None:
        with self.engine.begin() as connection:
            eligible = (self.runs.c.status.in_(["queued", "running", "retry_wait"])) & (self.runs.c.lease_until < now())
            if run_id:
                eligible &= self.runs.c.id == run_id
            # Retry timestamps live in versioned payloads, avoiding a schema migration for existing databases.
            candidates = connection.execute(select(self.runs.c.id, self.runs.c.payload).where(eligible).order_by(self.runs.c.created))
            row = next((item for item in candidates if (json.loads(item.payload).get("next_retry_at") or 0) <= now()), None)
            if row is None:
                return None
            changed = connection.execute(update(self.runs).where(eligible, self.runs.c.id == row.id).values(lease_owner=owner, lease_until=now() + seconds, status="running"))
            if changed.rowcount != 1:
                return None
        return self.get(row.id)

    def renew(self, run_id: str, owner: str, seconds: int) -> bool:
        with self.engine.begin() as connection:
            result = connection.execute(update(self.runs).where(self.runs.c.id == run_id, self.runs.c.lease_owner == owner, self.runs.c.lease_until > now()).values(lease_until=now() + seconds))
            return result.rowcount == 1

    def active(self, run_id: str, owner: str) -> bool:
        with self.engine.connect() as connection:
            row = connection.execute(select(self.runs.c.cancelled, self.runs.c.lease_owner, self.runs.c.lease_until).where(self.runs.c.id == run_id)).one()
        if row.lease_owner != owner or row.lease_until <= now():
            raise LeaseLost("Worker lease expired or was replaced")
        return not row.cancelled

    def save(self, run: Run, owner: str, kind: str, detail: dict | None = None) -> None:
        run.updated_at = now()
        final = run.status != "running"
        with self.engine.begin() as connection:
            result = connection.execute(update(self.runs).where(self.runs.c.id == run.id, self.runs.c.lease_owner == owner, self.runs.c.lease_until > now()).values(
                payload=run.model_dump_json(), status=run.status,
                lease_owner=None if final else owner, lease_until=0 if final else self.runs.c.lease_until))
            if result.rowcount != 1:
                raise LeaseLost("Stale worker cannot commit")
            connection.execute(insert(self.events).values(run_id=run.id, kind=kind, payload=json.dumps(detail or {}, ensure_ascii=False), created=now()))

    def cancel(self, run_id: str) -> str:
        """Cancel now when no worker holds the lease; otherwise let the owner stop at its next check."""
        self.get(run_id)
        with self.engine.begin() as connection:
            row = connection.execute(select(self.runs.c.payload, self.runs.c.status, self.runs.c.lease_until)
                                     .where(self.runs.c.id == run_id)).one()
            values: dict = {"cancelled": True}
            if row.status not in FINAL_STATUSES and row.lease_until < now():
                data = json.loads(row.payload)
                data.update(status="cancelled", updated_at=now(),
                            report=f"# RepoFix {run_id}\nStatus: cancelled\nCancellation requested before a worker completed the task.\nNo verified repair is claimed.")
                values.update(status="cancelled", payload=json.dumps(data, ensure_ascii=False), lease_owner=None, lease_until=0)
                connection.execute(insert(self.events).values(run_id=run_id, kind="cancelled", payload=json.dumps({"reason": "requested before completion"}, ensure_ascii=False), created=now()))
            connection.execute(update(self.runs).where(self.runs.c.id == run_id).values(**values))
        return run_id

    def resume(self, run_id: str) -> bool:
        with self.engine.begin() as connection:
            payload = connection.execute(select(self.runs.c.payload).where(self.runs.c.id == run_id)).scalar()
            if payload is None or (json.loads(payload).get("next_retry_at") or 0) > now():
                return False
            # Explicit resume resets only consecutive provider retries, never task budgets or source state.
            data = json.loads(payload)
            data.update(protocol_retries=0, provider_retries=0, next_retry_at=None)
            result = connection.execute(update(self.runs).where(self.runs.c.id == run_id, self.runs.c.status.in_(["paused_provider", "paused_protocol", "paused_configuration", "failed"]), self.runs.c.lease_until < now()).values(status="queued", cancelled=False, payload=json.dumps(data)))
            return result.rowcount == 1

    def event_list(self, run_id: str, after: int = 0) -> list[dict]:
        with self.engine.connect() as connection:
            rows = connection.execute(select(self.events).where(self.events.c.run_id == run_id, self.events.c.id > after).order_by(self.events.c.id).limit(200))
            return [{"id": row.id, "kind": row.kind, "data": json.loads(row.payload), "created": row.created} for row in rows]
