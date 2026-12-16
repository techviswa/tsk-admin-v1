"""Test helpers shared by the backend tests.

server.py used to hold every route and helper in one namespace, so `patch.object(server, "db", fake)` swapped the
database for all of them. Since the split into core/ and routes/, the same object is imported into several modules.
`patch_shared` keeps the old meaning: it swaps a name in server.py *and* in every split-out module that holds the
same object, so a test still replaces the database (or a helper) for the whole API at once.
"""
import sys
from unittest import mock

_FAMILY = ('server', 'core.', 'routes.')
_MISSING = object()


def _family_modules():
    import server  # noqa: F401  (imported lazily so each test file can set its environment first)
    return [m for name, m in list(sys.modules.items())
            if m is not None and (name == 'server' or name.startswith(_FAMILY[1:]))]


class patch_shared:
    """Like `patch.object(server, name, ...)`, applied everywhere `name` is shared. Context manager or start/stop."""

    def __init__(self, name, *args, **kwargs):
        self.name, self.args, self.kwargs = name, args, kwargs
        self._patches = []

    def start(self):
        holders = [m for m in _family_modules() if getattr(m, self.name, _MISSING) is not _MISSING]
        if not holders:
            raise AttributeError(f"No AdminCore module defines {self.name!r}")
        original = getattr(holders[0], self.name)
        first = mock.patch.object(holders[0], self.name, *self.args, **self.kwargs)
        value = first.start()
        self._patches.append(first)
        replacement = getattr(holders[0], self.name)
        for module in holders[1:]:
            if getattr(module, self.name) is original:
                p = mock.patch.object(module, self.name, replacement)
                p.start()
                self._patches.append(p)
        return value

    def stop(self):
        while self._patches:
            self._patches.pop().stop()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False


class patch_shared_multiple:
    """Like `patch.multiple(server, name=value, ...)`, applied everywhere each name is shared."""

    def __init__(self, **values):
        self._patches = [patch_shared(name, value) for name, value in values.items()]

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()
        return False
