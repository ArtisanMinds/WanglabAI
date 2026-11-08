import time
from typing import Any, Optional

from open_webui.env import REDIS_KEY_PREFIX


class RateLimiter:
    """
    General-purpose rate limiter using Redis with a rolling window strategy.
    Falls back to in-memory storage if Redis is not available.

    Redis is passed per call so request handlers use the application's async
    client instead of making blocking round trips on the event-loop thread
    (OpenWebUI d2e62db69).
    """

    def __init__(
        self,
        limit: int,
        window: int,
        bucket_size: int = 60,
        enabled: bool = True,
    ):
        """
        :param limit: Max allowed events in the window
        :param window: Time window in seconds
        :param bucket_size: Bucket resolution
        :param enabled: Turn on/off rate limiting globally
        """
        self.limit = limit
        self.window = window
        self.bucket_size = bucket_size
        self.num_buckets = window // bucket_size
        self.enabled = enabled
        # bucket index -> rate-limit key -> hits.  Keyed by bucket so one prune
        # drops every expired key, including unauthenticated sign-in emails
        # that are never seen again.  Per instance: pruning depends on this
        # limiter's own window.
        self._memory_store: dict[int, dict[str, int]] = {}

    def _bucket_key(self, key: str, bucket_index: int) -> str:
        return f"{REDIS_KEY_PREFIX}:ratelimit:{key.lower()}:{bucket_index}"

    def _current_bucket(self) -> int:
        return int(time.time()) // self.bucket_size

    def _prune_memory_store(self, now_bucket: int) -> None:
        min_bucket = now_bucket - self.num_buckets
        expired = [index for index in self._memory_store if index < min_bucket]
        for index in expired:
            del self._memory_store[index]

    async def is_limited(self, redis: Optional[Any], key: str) -> bool:
        """
        Main rate-limit check.
        Gracefully handles missing or failing Redis.
        """
        if not self.enabled:
            return False

        if redis is not None:
            try:
                return await self._is_limited_redis(redis, key)
            except Exception:
                return self._is_limited_memory(key)
        return self._is_limited_memory(key)

    async def get_count(self, redis: Optional[Any], key: str) -> int:
        if not self.enabled:
            return 0

        if redis is not None:
            try:
                return await self._get_count_redis(redis, key)
            except Exception:
                return self._get_count_memory(key)
        return self._get_count_memory(key)

    async def remaining(self, redis: Optional[Any], key: str) -> int:
        used = await self.get_count(redis, key)
        return max(0, self.limit - used)

    async def _is_limited_redis(self, redis: Any, key: str) -> bool:
        now_bucket = self._current_bucket()
        bucket_key = self._bucket_key(key, now_bucket)

        attempts = await redis.incr(bucket_key)
        if attempts == 1:
            await redis.expire(bucket_key, self.window + self.bucket_size)

        buckets = [
            self._bucket_key(key, now_bucket - i) for i in range(self.num_buckets + 1)
        ]
        counts = await redis.mget(buckets)
        total = sum(int(c) for c in counts if c)

        return total > self.limit

    async def _get_count_redis(self, redis: Any, key: str) -> int:
        now_bucket = self._current_bucket()
        buckets = [
            self._bucket_key(key, now_bucket - i) for i in range(self.num_buckets + 1)
        ]
        counts = await redis.mget(buckets)
        return sum(int(c) for c in counts if c)

    def _is_limited_memory(self, key: str) -> bool:
        now_bucket = self._current_bucket()
        self._prune_memory_store(now_bucket)

        current = self._memory_store.setdefault(now_bucket, {})
        current[key] = current.get(key, 0) + 1

        total = sum(counts.get(key, 0) for counts in self._memory_store.values())
        return total > self.limit

    def _get_count_memory(self, key: str) -> int:
        now_bucket = self._current_bucket()
        self._prune_memory_store(now_bucket)
        return sum(counts.get(key, 0) for counts in self._memory_store.values())
