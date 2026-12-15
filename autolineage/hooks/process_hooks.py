"""Bring child-process records back to the parent tracker.

``RF.py`` runs its split, fit, predict, and metric lines inside
``multiprocess.Process``. A spawned child is a new interpreter, so the
parent's patches are not there, and a forked child keeps its records in
its own memory. Either way the lines were invisible.

After tracking is installed, ``multiprocessing.Process`` and
``multiprocess.Process`` run the user's target in a wrapper. The wrapper
installs the hooks, rebinds early imports in the modules the child has
loaded, and writes the new records to a file. ``join`` reads that file
into the parent tracker.
"""

import atexit
import json
import os
import tempfile
import threading
from functools import wraps

_QUIET = "AUTOLINEAGE_QUIET"
_LOCK = threading.Lock()
_TRACKER = None
_REGISTRY = None
_PATCHED = []
_PENDING = {}
_ATEXIT = False


def install_process_capture(tracker, registry) -> None:
    """Record later child processes into ``tracker`` when they are joined."""
    global _TRACKER, _REGISTRY, _ATEXIT
    _TRACKER = tracker
    _REGISTRY = registry
    for mod_name in ("multiprocessing", "multiprocess"):
        try:
            mod = __import__(mod_name, fromlist=["Process"])
        except ImportError:
            continue
        process_cls = getattr(mod, "Process", None)
        if process_cls is not None:
            _patch(process_cls)
    if not _ATEXIT:
        atexit.register(_collect_pending)
        _ATEXIT = True


def uninstall_process_capture() -> None:
    """Restore ``Process`` and stop accepting child records."""
    global _TRACKER, _REGISTRY
    for cls, orig_init, orig_start, orig_join in _PATCHED:
        cls.__init__ = orig_init
        cls.start = orig_start
        cls.join = orig_join
    _PATCHED.clear()
    _TRACKER = None
    _REGISTRY = None


def _patch(process_cls) -> None:
    if getattr(process_cls.__init__, "_autolineage_wrapped", False):
        return
    orig_init = process_cls.__init__
    orig_start = process_cls.start
    orig_join = process_cls.join

    @wraps(orig_init)
    def __init__(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        target = getattr(self, "_target", None)
        if target is None or getattr(target, "_autolineage_child", False):
            return
        fd, path = tempfile.mkstemp(prefix="al-proc-", suffix=".json")
        os.close(fd)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._al_path = path
        with _LOCK:
            # The pid is the collector. A forked child inherits this map and
            # must not delete the file in its own atexit.
            _PENDING[path] = os.getpid()
        self._target = _child_entry
        self._args = (
            target,
            getattr(self, "_args", ()),
            getattr(self, "_kwargs", {}) or {},
            path,
        )
        self._kwargs = {}

    __init__._autolineage_wrapped = True

    @wraps(orig_start)
    def start(self, *args, **kwargs):
        old = os.environ.get(_QUIET)
        os.environ[_QUIET] = "1"
        try:
            return orig_start(self, *args, **kwargs)
        finally:
            if old is None:
                os.environ.pop(_QUIET, None)
            else:
                os.environ[_QUIET] = old

    @wraps(orig_join)
    def join(self, timeout=None):
        result = orig_join(self, timeout)
        if getattr(self, "exitcode", None) is not None:
            _collect(getattr(self, "_al_path", None))
        return result

    process_cls.__init__ = __init__
    process_cls.start = start
    process_cls.join = join
    _PATCHED.append((process_cls, orig_init, orig_start, orig_join))


def _child_entry(target, args, kwargs, path):
    # Fork copies the parent's pending-file map. Drop it so this process
    # cannot collect, or delete, a file that belongs to its parent.
    with _LOCK:
        _PENDING.clear()
    tracker, registry = _child_tracker()
    if registry is not None:
        _rebind_loaded_user_modules(registry)
    before = len(tracker.records)
    try:
        return target(*args, **(kwargs or {}))
    finally:
        _write_records(path, tracker.records[before:])


_child_entry._autolineage_child = True


def _child_tracker():
    """The tracker the hooks are writing to in this process.

    A fork inherits the parent's hooks, and those hooks close over the
    parent's tracker. ``start_tracking`` would build a second, empty one
    and the file would go out blank. A spawned child has no tracker yet,
    so it installs hooks in the normal way.
    """
    if _TRACKER is not None:
        return _TRACKER, _REGISTRY
    from autolineage.auto import _get_state, start_tracking
    tracker = start_tracking()
    return tracker, _get_state().registry


def _rebind_loaded_user_modules(registry) -> None:
    """Rebind early imports in every non-library module already loaded.

    A spawned child imports the script before this wrapper runs, so names
    such as ``train_test_split`` point at the unhooked functions. The
    script is not always ``__main__`` (pytest loads it as a test module;
    spawn also aliases ``__mp_main__``).
    """
    import sys

    from autolineage.hooks import _is_library_frame

    seen = set()
    for mod in list(sys.modules.values()):
        if mod is None or id(mod) in seen:
            continue
        seen.add(id(mod))
        filename = getattr(mod, "__file__", None)
        if not isinstance(filename, str):
            continue
        try:
            if _is_library_frame(filename):
                continue
        except Exception:
            continue
        registry.rebind_module(mod)


def _write_records(path, records) -> None:
    from autolineage.checks import _jsonable_record

    payload = []
    for rec in records:
        try:
            payload.append(_jsonable_record(rec, root=None))
        except Exception:
            continue
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _collect(path) -> None:
    if not path:
        return
    with _LOCK:
        owner = _PENDING.get(path)
        if owner is not None and owner != os.getpid():
            return
        pending = path in _PENDING
        _PENDING.pop(path, None)
    if _TRACKER is None:
        return
    if not pending and not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception:
        payload = []
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not isinstance(payload, list):
        return
    from autolineage.core import TransformationRecord

    for item in payload:
        if not isinstance(item, dict):
            continue
        for key in ("input_shape", "output_shape"):
            if isinstance(item.get(key), list):
                item[key] = tuple(item[key])
        try:
            _TRACKER.record(TransformationRecord(**item))
        except Exception:
            continue


def _collect_pending() -> None:
    with _LOCK:
        paths = list(_PENDING)
    for path in paths:
        _collect(path)
