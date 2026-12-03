"""Old package names that still work: `jobhub` stands for `jobarr`, and `jobwatch` for
`jobarr.feed`. `import jobhub.x` gives the very same module object as `import jobarr.x`, so
nothing runs twice and a class such as PluginError exists once. Stdlib only."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys


class _AliasLoader(importlib.abc.Loader):
    """Hands back the real module. It also lends `runpy` the real module's code, so that
    `python -m jobarr.worker` runs."""

    def __init__(self, real_name: str) -> None:
        self.real_name = real_name
        self._real_spec = None

    def create_module(self, spec):
        module = importlib.import_module(self.real_name)
        # The import machinery overwrites __spec__ on the module it gets back; keep the real one.
        self._real_spec = getattr(module, "__spec__", None)
        return module

    def exec_module(self, module) -> None:
        if self._real_spec is not None:
            module.__spec__ = self._real_spec

    def _real_loader(self):
        spec = importlib.util.find_spec(self.real_name)
        return spec.loader if spec is not None else None

    def get_code(self, fullname):
        return self._real_loader().get_code(self.real_name)

    def get_source(self, fullname):
        return self._real_loader().get_source(self.real_name)

    def is_package(self, fullname):
        return self._real_loader().is_package(self.real_name)


class _AliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, old: str, new: str) -> None:
        self.old, self.new = old, new

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(self.old + ".") or fullname == self.old + ".__main__":
            return None  # the alias package's own __main__.py is real; the path finder has it
        real_name = self.new + fullname[len(self.old):]
        try:
            real = importlib.util.find_spec(real_name)
        except (ImportError, ValueError):
            return None
        if real is None:
            return None
        return importlib.machinery.ModuleSpec(
            fullname, _AliasLoader(real_name), is_package=real.submodule_search_locations is not None)


def install(old: str, new: str) -> None:
    """Make `old.<anything>` mean `new.<anything>`. Safe to call twice."""
    if any(isinstance(f, _AliasFinder) and f.old == old for f in sys.meta_path):
        return
    # It must come before the path finder: a subpackage such as `jobwatch.fetchers` is the real
    # module, so its __path__ is the real folder, and the path finder would load a second copy
    # of `jobwatch.fetchers.workday` from it. The finder claims only names under `old.`.
    where = next((i for i, f in enumerate(sys.meta_path) if f is importlib.machinery.PathFinder),
                 len(sys.meta_path))
    sys.meta_path.insert(where, _AliasFinder(old, new))
