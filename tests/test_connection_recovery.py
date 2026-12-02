"""Offline regressions for a live worker whose Telethon reconnects are exhausted."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp.test_utils import TestClient, TestServer
from telethon.tl.types import PeerChannel

from telegram_worker.app import (
    ForwardRequest,
    MessageUnit,
    ResolveSourceRequest,
    ResourceBlock,
    StateStore,
    TelegramForwarder,
    build_app,
)


class RecoverableClient:
    """Model the public Telethon API after its finite reconnect loop gives up."""

    def __init__(self):
        self.connected = True
        self.authorized = True
        self.connect_calls = 0
        self.authorization_calls = 0
        self.forward_calls = 0
        self.connect_error = None

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connect_calls += 1
        await asyncio.sleep(0)  # expose uncoordinated concurrent reconnect attempts
        if self.connect_error:
            raise self.connect_error
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        self.authorization_calls += 1
        # Telethon can return cached authorization even while disconnected.
        return self.authorized

    def require_connection(self):
        if not self.connected:
            raise ConnectionError("Cannot send requests while disconnected")

    async def get_entity(self, value):
        self.require_connection()
        return PeerChannel(123 if value == "source" else 456)

    async def iter_messages(self, _peer, **_kwargs):
        self.require_connection()
        for message in []:
            yield message

    async def forward_messages(self, *_args, **_kwargs):
        self.require_connection()
        self.forward_calls += 1
        self.connected = False
        # Telegram may have accepted the write; the response was lost.
        raise ConnectionError("connection lost after sending forward")


class ConnectionRecoveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = StateStore(Path(self.directory.name) / "state.json")
        self.client = RecoverableClient()
        self.forwarder = TelegramForwarder(self.client, self.state)

    async def test_next_read_recovers_same_client_after_reconnect_exhaustion(self):
        command = ResolveSourceRequest.parse({"source": "source"})
        first = await self.forwarder.resolve_source(command)
        self.assertTrue(first["accessible"])
        self.assertEqual(self.client.connect_calls, 0)

        self.client.connected = False  # finite Telethon auto-reconnect exhausted
        second = await self.forwarder.resolve_source(command)

        self.assertEqual(second["sourceId"], first["sourceId"])
        self.assertEqual(self.client.connect_calls, 1)
        self.assertIs(self.forwarder.client, self.client)

    async def test_next_follow_recovers_before_first_telegram_read(self):
        self.state.save_cursor(-1000000000123, 100)
        self.forwarder._estimate_baseline = AsyncMock(return_value=SimpleNamespace(
            threshold=0.01, sample_count=50, scanned_messages=50,
            confidence="high", cache_hit=True,
        ))
        self.client.connected = False

        result = await self.forwarder.forward_unread(ForwardRequest.parse({
            "source": "source", "target": "target", "dryRun": True,
            "requestId": "follow-after-disconnect",
        }))

        self.assertTrue(result["dryRun"])
        self.assertEqual(result["requestId"], "follow-after-disconnect")
        self.assertEqual(self.client.connect_calls, 1)
        self.assertEqual(self.client.forward_calls, 0)
        self.assertEqual(self.state.cursor(-1000000000123), 100)

    async def test_concurrent_reads_share_one_reconnect(self):
        self.client.connected = False
        command = ResolveSourceRequest.parse({"source": "source"})

        results = await asyncio.gather(*(
            self.forwarder.resolve_source(command) for _ in range(12)
        ))

        self.assertTrue(all(result["accessible"] for result in results))
        self.assertEqual(self.client.connect_calls, 1)

    async def test_failed_reconnect_does_not_poison_next_request(self):
        self.client.connected = False
        self.client.connect_error = ConnectionError("Connection to Telegram failed 5 time(s)")
        command = ResolveSourceRequest.parse({"source": "source"})
        with self.assertRaises(ConnectionError):
            await self.forwarder.resolve_source(command)
        self.assertEqual(self.client.connect_calls, 1)

        self.client.connect_error = None
        result = await self.forwarder.resolve_source(command)
        self.assertTrue(result["accessible"])
        self.assertEqual(self.client.connect_calls, 2)

    async def test_reconnect_does_not_login_or_proceed_with_unauthorized_session(self):
        self.client.connected = False
        self.client.authorized = False
        self.client.get_entity = AsyncMock(side_effect=AssertionError("must not read"))

        with self.assertRaisesRegex(RuntimeError, "session is not authorized"):
            await self.forwarder.resolve_source(ResolveSourceRequest.parse({"source": "source"}))

        self.assertFalse(self.client.is_connected())
        self.assertEqual(self.client.connect_calls, 1)
        self.assertEqual(self.client.forward_calls, 0)
        self.client.get_entity.assert_not_awaited()

    async def test_recovery_never_replays_unknown_forward_write(self):
        request = ForwardRequest.parse({
            "source": "source", "target": "target", "requestId": "unknown-write",
        })
        resource = ResourceBlock([MessageUnit([SimpleNamespace(id=101)])])

        with self.assertRaisesRegex(ConnectionError, "after sending forward"):
            await self.forwarder._send_resource_groups(
                PeerChannel(456), PeerChannel(123), -1000000000123, resource, request,
            )

        self.assertEqual(self.client.forward_calls, 1)
        self.assertEqual(self.client.connect_calls, 0)
        self.assertIsNone(self.forwarder.ledger.command_result("unknown-write", "FORWARD"))
        self.assertIsNone(self.state.cursor(-1000000000123))

    async def test_completed_request_id_is_replayed_without_reconnect_or_write(self):
        self.forwarder.ledger.record_command_result("completed", "FORWARD", {"sent": 1})
        self.client.connected = False

        result = await self.forwarder.forward_unread(ForwardRequest.parse({
            "source": "source", "target": "target", "requestId": "completed",
        }))

        self.assertTrue(result["replayedResponse"])
        self.assertEqual(self.client.connect_calls, 0)
        self.assertEqual(self.client.forward_calls, 0)

    async def test_health_reports_disconnected_despite_cached_authorization(self):
        self.client.connected = False
        config = SimpleNamespace(
            state_path=Path(self.directory.name) / "state.json", api_token="test-token",
        )
        async with TestClient(TestServer(build_app(config, self.client))) as http:
            response = await http.get("/health")
            body = await response.json()

        self.assertEqual(response.status, 503)
        self.assertEqual(body["status"], "disconnected")
        self.assertFalse(body["connected"])
        self.assertEqual(self.client.connect_calls, 0)
        self.assertEqual(self.client.authorization_calls, 0)

    async def test_health_reports_connected_authorized_and_unauthorized_states(self):
        config = SimpleNamespace(
            state_path=Path(self.directory.name) / "state.json", api_token="test-token",
        )
        async with TestClient(TestServer(build_app(config, self.client))) as http:
            response = await http.get("/health")
            body = await response.json()
            self.assertEqual(response.status, 200)
            self.assertEqual(body["status"], "ok")
            self.assertTrue(body["connected"])
            self.assertTrue(body["authorized"])

            self.client.authorized = False
            response = await http.get("/health")
            body = await response.json()
            self.assertEqual(response.status, 503)
            self.assertEqual(body["status"], "unauthorized")
            self.assertTrue(body["connected"])
            self.assertFalse(body["authorized"])
            self.assertEqual(self.client.connect_calls, 0)


if __name__ == "__main__":
    unittest.main()
