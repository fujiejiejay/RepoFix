"""Optional Redis dispatch: Streams wake workers, Pub/Sub wakes SSE; SQL stays authoritative."""
from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Any

from .config import Settings

log = logging.getLogger(__name__)


def event_channel(prefix: str, run_id: str) -> str:
    return f"{prefix}{run_id}"


class Broker:
    """A wake-up layer, not a source of truth: losing or duplicating a message is safe."""

    enabled = False

    def publish_task(self, run_id: str) -> None:
        return None

    def claim_task(self, timeout: float = 2.0) -> str | None:
        return None

    def publish_event(self, run_id: str) -> None:
        return None

    def close(self) -> None:
        return None

    def status(self) -> dict:
        return {"enabled": False}


class NullBroker(Broker):
    def __init__(self, reason: str = ""):
        self.reason = reason

    def status(self) -> dict:
        return {"enabled": False, "reason": self.reason}


class RedisBroker(Broker):
    """Task ids travel through a Stream; the database claim still decides who may run."""

    enabled = True

    def __init__(self, url: str, stream: str, group: str, consumer: str, lease_seconds: int,
                 event_prefix: str, client: Any | None = None):
        if client is None:
            import redis
            client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=5)
            client.ping()
        self.client = client
        self.stream, self.group, self.consumer = stream, group, consumer
        self.event_prefix = event_prefix
        self.lease_ms = max(1000, lease_seconds * 1000)
        try:
            # Start at "$": a new worker group must not replay the whole stream backlog;
            # tasks already in the database are still picked up by the polling fallback.
            self.client.xgroup_create(stream, group, id="$", mkstream=True)
        except Exception as error:
            if "BUSYGROUP" not in str(error):
                raise

    def publish_task(self, run_id: str) -> None:
        try:
            self.client.xadd(self.stream, {"run_id": run_id}, maxlen=10_000, approximate=True)
        except Exception as error:
            log.warning("Redis task publish failed; database polling will pick it up: %s", error)

    def claim_task(self, timeout: float = 2.0) -> str | None:
        try:
            response = self.client.xreadgroup(self.group, self.consumer, {self.stream: ">"},
                                              count=1, block=max(1, int(timeout * 1000)))
        except Exception as error:
            log.warning("Redis task claim failed; falling back to database polling: %s", error)
            return None
        if not response:
            return self._reclaim()
        return self._take(response[0][1] if response else [])

    def _take(self, messages: list) -> str | None:
        if not messages:
            return None
        message_id, fields = messages[0]
        try:
            self.client.xack(self.stream, self.group, message_id)
        except Exception:
            pass
        run_id = fields.get("run_id")
        return str(run_id) if run_id else None

    def _reclaim(self) -> str | None:
        """Only needed for a worker that crashed between XREADGROUP and XACK."""
        try:
            result = self.client.xautoclaim(self.stream, self.group, self.consumer,
                                            min_idle_time=self.lease_ms, start_id="0-0", count=1)
        except Exception:
            return None
        return self._take(result[1] if len(result) > 1 else [])

    def publish_event(self, run_id: str) -> None:
        try:
            self.client.publish(event_channel(self.event_prefix, run_id), "1")
        except Exception as error:
            log.warning("Redis event publish failed; SSE keeps polling: %s", error)

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass

    def status(self) -> dict:
        return {"enabled": True, "stream": self.stream, "group": self.group, "consumer": self.consumer}


class AsyncSubscriber:
    """Used by SSE only; a broken subscription degrades to database polling."""

    def __init__(self, client: Any, pubsub: Any):
        self.client, self.pubsub = client, pubsub
        self.broken = False

    async def wait(self, timeout: float) -> bool:
        if self.broken:
            # Degrade to the same cadence as database polling instead of busy-looping.
            await asyncio.sleep(timeout)
            return False
        try:
            message = await self.pubsub.get_message(ignore_subscribe_messages=True, timeout=timeout)
            return message is not None
        except Exception as error:
            log.warning("Redis event subscription failed; SSE keeps polling: %s", error)
            self.broken = True
            await asyncio.sleep(timeout)
            return False

    async def close(self) -> None:
        for step in (self.pubsub.unsubscribe, self.pubsub.aclose, self.client.aclose):
            try:
                await step()
            except Exception:
                pass


async def open_subscriber(settings: Settings, run_id: str) -> AsyncSubscriber | None:
    if not settings.redis_url:
        return None
    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(settings.redis_url, decode_responses=True,
                                   socket_connect_timeout=1, socket_timeout=5)
        pubsub = client.pubsub()
        await pubsub.subscribe(event_channel(settings.event_channel_prefix, run_id))
        # Consume the subscribe acknowledgement so the first wait can carry a real event.
        await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05)
        return AsyncSubscriber(client, pubsub)
    except Exception as error:
        log.warning("Redis subscription unavailable for %s: %s", run_id, error)
        return None


def broker_from_settings(settings: Settings) -> Broker:
    if not settings.redis_url:
        return NullBroker("REPOFIX_REDIS_URL is not set")
    try:
        consumer = f"{socket.gethostname()}:{os.getpid()}"
        return RedisBroker(settings.redis_url, settings.queue_stream, settings.queue_group,
                           consumer, settings.lease_seconds, settings.event_channel_prefix)
    except Exception as error:
        log.warning("Redis unavailable; using database polling: %s", error)
        return NullBroker(f"Redis unavailable ({type(error).__name__})")
