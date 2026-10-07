"""Short-lived account/Executor directory cache shared by watch and list readers."""
import asyncio
import time
from collections import OrderedDict


class WorkspaceListingCache:
    """Coalesce a listing without allowing cancelled readers to cancel each other."""
    def __init__(self, ttl=1.5, max_entries=512, clock=time.monotonic):
        self.ttl, self.max_entries, self.clock = ttl, max_entries, clock
        self.values = OrderedDict()
        self.pending = {}
        self.observers = {}

    def observe(self, namespace, wakeup):
        """Wake retained pollers on scoped mutations; return their disposer."""
        observers = self.observers.setdefault(namespace, set())
        observers.add(wakeup)

        def dispose():
            observers.discard(wakeup)
            if not observers and self.observers.get(namespace) is observers:
                self.observers.pop(namespace)

        return dispose

    async def read(self, key, producer):
        cached = self.values.get(key)
        if cached is not None:
            if cached[0] > self.clock():
                self.values.move_to_end(key)
                return cached[1]
            self.values.pop(key, None)
        task = self.pending.get(key)
        if task is None:
            if len(self.pending) >= self.max_entries:
                return await producer()
            async def load():
                try:
                    value = await producer()
                    if self.pending.get(key) is asyncio.current_task() and value[0] < 400:
                        self.values[key] = (self.clock() + self.ttl, value)
                        self.values.move_to_end(key)
                        while len(self.values) > self.max_entries:
                            self.values.popitem(last=False)
                    return value
                finally:
                    if self.pending.get(key) is asyncio.current_task():
                        self.pending.pop(key, None)
            task = asyncio.create_task(load())
            self.pending[key] = task
            # A cancelled consumer may leave no awaiter; retrieve failures explicitly.
            task.add_done_callback(lambda finished: None if finished.cancelled() else finished.exception())
        return await asyncio.shield(task)

    def invalidate(self, namespace):
        """Retire both cached and in-flight publications for this conversation."""
        for mapping in (self.values, self.pending):
            for key in tuple(mapping):
                if key[0] == namespace:
                    mapping.pop(key, None)
        for wakeup in self.observers.get(namespace, ()):
            wakeup.set()
