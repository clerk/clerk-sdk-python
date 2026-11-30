import time
from typing import Dict, Generic, Optional, Tuple, TypeVar

T = TypeVar('T')

class Cache(Generic[T]):
    """ In-memory cache with expiration. """

    def __init__(self) -> None:
        self.cache: Dict[str, Tuple[T, float]] = {}
        self.expiration_time = 300 # 5 minutes

    def set(self, key: Optional[str], value: T):
        if key is None:
            return

        self.cache[key] = (value, time.time() + self.expiration_time)

    def delete(self, key: Optional[str]):
        if key is not None:
            self.cache.pop(key, None)

    def get(self, key: Optional[str]) -> Optional[T]:
        if key is None:
            return None

        if key in self.cache:
            value, expiration = self.cache[key]

            if time.time() < expiration:
                return value

            del self.cache[key]

        return None
