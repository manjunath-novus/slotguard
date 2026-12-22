"""Bound the memory used by password work and keep it off the event loop."""

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.low_level import Type
from pydantic import SecretStr


class Passwords:
    def __init__(self) -> None:
        self._hasher = PasswordHasher(
            time_cost=2, memory_cost=19456, parallelism=1, type=Type.ID
        )
        self._limit = CapacityLimiter(2)

    async def hash(self, secret: SecretStr) -> str:
        return await to_thread.run_sync(
            self._hasher.hash, secret.get_secret_value(), limiter=self._limit
        )

    async def verify(self, encoded: str, secret: SecretStr) -> bool:
        try:
            return await to_thread.run_sync(
                self._hasher.verify,
                encoded,
                secret.get_secret_value(),
                limiter=self._limit,
            )
        except (InvalidHashError, VerificationError):
            return False
