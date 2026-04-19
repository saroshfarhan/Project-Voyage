"""
Unit tests for app/core/redis.py helpers.

We mock the redis.asyncio client so no actual Redis connection is needed.

asyncio_mode = "auto" in pyproject.toml means every async def is automatically
treated as an asyncio test — no pytestmark needed here.
"""
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core import redis as redis_module


class TestChannelConstants:
    def test_positions_channel_defined(self):
        assert redis_module.CHANNEL_POSITIONS == "voyage:live:positions"

    def test_alerts_channel_defined(self):
        assert redis_module.CHANNEL_ALERTS == "voyage:live:alerts"


# Sync tests — NOT marked asyncio (plain functions don't need the mark)
def test_get_redis_returns_same_instance_on_repeated_calls():
    """Pool should be a singleton — not recreated on every call."""
    with patch("redis.asyncio.from_url") as mock_from_url:
        mock_from_url.return_value = MagicMock()
        redis_module._pool = None  # reset singleton

        r1 = redis_module.get_redis()
        r2 = redis_module.get_redis()
        assert r1 is r2
        mock_from_url.assert_called_once()

    redis_module._pool = None  # clean up


def test_get_redis_creates_pool_with_correct_url():
    with patch("redis.asyncio.from_url") as mock_from_url:
        mock_from_url.return_value = MagicMock()
        redis_module._pool = None

        redis_module.get_redis()

        call_args = mock_from_url.call_args
        # First positional arg is the URL
        assert "redis://" in call_args[0][0]

    redis_module._pool = None


class TestPublish:
    async def test_publish_serialises_dict_to_json(self):
        mock_redis = AsyncMock()
        mock_redis.publish = AsyncMock()

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.publish("test:channel", {"key": "value", "num": 42})

        mock_redis.publish.assert_called_once()
        channel, payload = mock_redis.publish.call_args[0]
        assert channel == "test:channel"
        decoded = json.loads(payload)
        assert decoded["key"] == "value"
        assert decoded["num"] == 42

    async def test_publish_handles_nested_dict(self):
        mock_redis = AsyncMock()
        mock_redis.publish = AsyncMock()

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.publish("ch", {"nested": {"a": 1}})

        _, raw = mock_redis.publish.call_args[0]
        assert json.loads(raw)["nested"]["a"] == 1

    async def test_publish_calls_correct_channel(self):
        mock_redis = AsyncMock()
        mock_redis.publish = AsyncMock()

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.publish(redis_module.CHANNEL_POSITIONS, {"type": "vessel"})

        channel, _ = mock_redis.publish.call_args[0]
        assert channel == "voyage:live:positions"


class TestClose:
    async def test_close_resets_pool_to_none(self):
        mock_redis = AsyncMock()
        redis_module._pool = mock_redis

        await redis_module.close()

        mock_redis.aclose.assert_called_once()
        assert redis_module._pool is None

    async def test_close_is_idempotent_when_pool_is_none(self):
        redis_module._pool = None
        # Should not raise
        await redis_module.close()
        assert redis_module._pool is None


class TestDataFreshness:
    """Tests for record_fetch / get_last_fetch / get_all_last_fetches."""

    async def test_record_fetch_writes_iso_timestamp(self):
        """record_fetch stores an ISO-8601 string under the correct key."""
        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock()

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.record_fetch("opensky")

        mock_redis.set.assert_called_once()
        key, value = mock_redis.set.call_args[0]
        assert key == "voyage:last_fetch:opensky"
        # Value should be parseable as ISO datetime
        from datetime import datetime
        dt = datetime.fromisoformat(value)
        assert dt.tzinfo is not None

    async def test_record_fetch_uses_source_in_key(self):
        """Different sources get different Redis keys."""
        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock()

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.record_fetch("gdelt")

        key, _ = mock_redis.set.call_args[0]
        assert "gdelt" in key

    async def test_get_last_fetch_returns_stored_value(self):
        mock_redis = AsyncMock()
        mock_redis.get = AsyncMock(return_value="2024-06-01T10:00:00+00:00")

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            result = await redis_module.get_last_fetch("opensky")

        assert result == "2024-06-01T10:00:00+00:00"

    async def test_get_last_fetch_returns_none_when_key_missing(self):
        mock_redis = AsyncMock()
        mock_redis.get = AsyncMock(return_value=None)

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            result = await redis_module.get_last_fetch("opensky")

        assert result is None

    async def test_get_all_last_fetches_returns_dict_keyed_by_source(self):
        mock_redis = AsyncMock()
        # mget returns values in the same order as the keys requested
        mock_redis.mget = AsyncMock(return_value=["2024-06-01T10:00:00+00:00", None, "2024-06-01T09:00:00+00:00"])

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            result = await redis_module.get_all_last_fetches(["opensky", "gdelt", "hapi"])

        assert result["opensky"] == "2024-06-01T10:00:00+00:00"
        assert result["gdelt"] is None
        assert result["hapi"] == "2024-06-01T09:00:00+00:00"

    async def test_get_all_last_fetches_calls_mget_once(self):
        """Should use mget (one round-trip) not multiple get calls."""
        mock_redis = AsyncMock()
        mock_redis.mget = AsyncMock(return_value=[None, None])

        with patch.object(redis_module, "get_redis", return_value=mock_redis):
            await redis_module.get_all_last_fetches(["opensky", "hapi"])

        mock_redis.mget.assert_called_once()
