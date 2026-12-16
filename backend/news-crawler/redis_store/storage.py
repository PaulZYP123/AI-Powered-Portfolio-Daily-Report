"""Redis connection and atomic news storage script."""
import os
import redis.asyncio as redis

# Check key types before writing: a wrong-type error must not leave a seen
# marker without its corresponding payload. Lua also prevents concurrent
# crawls from interleaving SADD, RPUSH, and expiry updates.
STORE_NEWS = """
local seen_type = redis.call('TYPE', KEYS[1]).ok
local data_type = redis.call('TYPE', KEYS[2]).ok
if seen_type ~= 'none' and seen_type ~= 'set' then
    return redis.error_reply('seen key must be a set')
end
if data_type ~= 'none' and data_type ~= 'list' then
    return redis.error_reply('data key must be a list')
end
local added = redis.call('SADD', KEYS[1], ARGV[1])
if added == 1 then
    redis.call('RPUSH', KEYS[2], ARGV[2])
end
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('EXPIRE', KEYS[2], ARGV[3])
return added
"""


def redis_client() -> redis.Redis:
    return redis.from_url(
        os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
    )

