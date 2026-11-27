import asyncio
import time

import fakeredis

from repofix.broker import AsyncSubscriber, NullBroker, RedisBroker, broker_from_settings, event_channel, open_subscriber
from repofix.cli import demo_provider
from repofix.domain.models import TaskRequest
from repofix.services.tasks import TaskService


def fake_broker():
    client = fakeredis.FakeRedis(decode_responses=True)
    broker = RedisBroker("redis://unused", "repofix:tasks", "repofix:workers", "test", 60,
                         "repofix:events:", client=client)
    return broker, client


def test_disabled_broker_is_a_noop(settings):
    broker = broker_from_settings(settings)
    assert isinstance(broker, NullBroker) and not broker.enabled
    assert broker.claim_task(0.01) is None


def test_unreachable_redis_falls_back(settings):
    settings.redis_url = "redis://127.0.0.1:1/0"
    broker = broker_from_settings(settings)
    assert isinstance(broker, NullBroker) and not broker.enabled


def test_stream_dispatch_acks_the_message():
    broker, client = fake_broker()
    broker.publish_task("a" * 32)
    assert client.xlen("repofix:tasks") == 1
    assert broker.claim_task(0.1) == "a" * 32
    assert client.xpending("repofix:tasks", "repofix:workers")["pending"] == 0


def test_task_creation_publishes_and_duplicate_delivery_does_not_rerun(settings):
    broker, client = fake_broker()
    service = TaskService(settings, demo_provider("pagination"))
    service.broker = broker
    run_id = service.create(TaskRequest(repository="demo-pagination", issue="Fix pagination"))
    assert client.xlen("repofix:tasks") == 1
    assert service.process_one(broker.claim_task(0.1)) == run_id
    broker.publish_task(run_id)
    assert service.process_one(broker.claim_task(0.1)) is None
    service.close()


def test_async_subscriber_wakes_on_publish():
    async def scenario():
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        pubsub = client.pubsub()
        await pubsub.subscribe(event_channel("repofix:events:", "run"))
        await client.publish(event_channel("repofix:events:", "run"), "1")
        subscriber = AsyncSubscriber(client, pubsub)
        woken = False
        for _ in range(2):  # the first read consumes the subscribe acknowledgement
            if await subscriber.wait(1.0):
                woken = True
                break
        assert woken
        await subscriber.close()

    asyncio.run(scenario())


def test_broken_subscriber_degrades_to_polling():
    async def scenario():
        subscriber = AsyncSubscriber(None, None)
        subscriber.broken = True
        started = time.monotonic()
        assert await subscriber.wait(0.05) is False
        assert time.monotonic() - started >= 0.04

    asyncio.run(scenario())


def test_no_async_subscriber_without_redis(settings):
    assert asyncio.run(open_subscriber(settings, "run")) is None
