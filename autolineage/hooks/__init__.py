"""
Base hook provider interface.

Every library plugin implements ``BaseHookProvider``.
"""

from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Dict, Any, List, Optional, Tuple
import json
import os
import sys
import threading
import time

from ..core.tracker import UnifiedTracker
from ..core import TransformationRecord
from ..checks import annotate_output, measuring
from ..privacy import redact_params

# Package directory, not the repo root: user scripts live next to the
# repo and must still be stamped with their own file and line.
_PKG_DIR = os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir)))
_STDLIB_DIR = os.path.normcase(os.path.abspath(os.path.dirname(os.__file__)))

TRACK_LIBRARIES_ENV_VAR = "AUTOLINEAGE_TRACK_LIBRARIES"
USER_PACKAGES_ENV_VAR = "AUTOLINEAGE_USER_PACKAGES"


def _source_stamp_enabled() -> bool:
    """False when ``AUTOLINEAGE_SOURCE_STAMP=0``.

    Stamping records the caller's file and line. It does not store the
    source line text; that requires ``AUTOLINEAGE_SOURCE_TEXT=1``. Both stay
    off when this is set.
    """
    return os.environ.get("AUTOLINEAGE_SOURCE_STAMP", "1") != "0"


def _track_libraries_enabled() -> bool:
    """True when ``AUTOLINEAGE_TRACK_LIBRARIES`` opts in to library-internal calls."""
    return os.environ.get(TRACK_LIBRARIES_ENV_VAR, "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


@lru_cache(maxsize=64)
def _parse_user_packages(raw: str) -> Tuple[Tuple[str, ...], ...]:
    """Parse comma-separated package names from ``AUTOLINEAGE_USER_PACKAGES``."""
    entries = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        segs = tuple(
            s.strip().replace("-", "_").lower()
            for s in cleaned.split(".")
            if s.strip()
        )
        if segs:
            entries.append(segs)
    return tuple(entries)


def _matches_user_package(parts: list,
                          user_packages: Tuple[Tuple[str, ...], ...]) -> bool:
    idx = -1
    for i, part in enumerate(parts):
        if part in ("site-packages", "dist-packages"):
            idx = i
    if idx < 0 or idx + 1 >= len(parts):
        return False
    tail = parts[idx + 1:]
    for pkg_segs in user_packages:
        n = len(pkg_segs)
        if len(tail) < n:
            continue
        matched = True
        for i in range(n):
            seg = tail[i].lower()
            if i == n - 1:
                for ext in (".py", ".pyc", ".pyd", ".so"):
                    if seg.endswith(ext):
                        seg = seg[:-len(ext)]
                        break
            if seg != pkg_segs[i]:
                matched = False
                break
        if matched:
            return True
    return False


@lru_cache(maxsize=512)
def _is_installed_library_frame_cached(filename: str, user_packages_raw: str) -> bool:
    """True for frames inside autolineage or an installed third-party library."""
    if not filename or filename.startswith("<"):
        return False
    norm = os.path.normcase(os.path.abspath(filename))
    if norm.startswith(_PKG_DIR + os.sep):
        return True
    parts = norm.split(os.sep)
    if "site-packages" in parts or "dist-packages" in parts:
        user_packages = _parse_user_packages(user_packages_raw)
        if user_packages and _matches_user_package(parts, user_packages):
            return False
        return True
    return False


def _is_installed_library_frame(filename: str) -> bool:
    return _is_installed_library_frame_cached(
        filename, os.environ.get(USER_PACKAGES_ENV_VAR, ""),
    )


@lru_cache(maxsize=512)
def _is_library_frame_cached(filename: str, user_packages_raw: str) -> bool:
    """True for frames that are not the caller's script, notebook, or named package."""
    if not filename or filename.startswith("<"):
        return not filename.startswith("<ipython-input")
    if _is_installed_library_frame_cached(filename, user_packages_raw):
        return True
    norm = os.path.normcase(os.path.abspath(filename))
    if norm.startswith(_STDLIB_DIR + os.sep):
        return True
    return False


def _is_library_frame(filename: str) -> bool:
    """True for frames that are not the caller's script, notebook, or named package."""
    return _is_library_frame_cached(
        filename, os.environ.get(USER_PACKAGES_ENV_VAR, ""),
    )


def _skip_library_caller() -> bool:
    """True when the direct caller of the invoking hook is an installed library."""
    if _track_libraries_enabled():
        return False
    try:
        frame = sys._getframe(2)
    except ValueError:
        return False
    return _is_installed_library_frame(frame.f_code.co_filename)


def _caller_source() -> Tuple[Optional[str], Optional[int]]:
    """First frame outside this package, the stdlib, and installed libraries."""
    frame = sys._getframe(0)
    while frame is not None:
        filename = frame.f_code.co_filename
        if not _is_library_frame(filename):
            return os.path.abspath(filename), frame.f_lineno
        frame = frame.f_back
    return None, None


class _ThreadState(threading.local):
    """Reentrancy state for one thread.

    A depth counter shared by every thread makes two concurrent calls look
    nested, and the second one is dropped. Each thread counts its own.
    """

    hook_depth = 0
    estimator_depth = 0
    suppress = False


def _library_worker_thread() -> bool:
    """True on a non-main thread with no user code on its stack.

    A pool thread started by a library (the trees of a forest predicting
    in parallel) has only library frames. Its calls are internals of a call
    the user made on another thread, so they are not recorded. A thread whose
    target is a user function has that function on its stack and is recorded.
    """
    if threading.current_thread() is threading.main_thread():
        return False
    return _caller_source()[0] is None


def _stamp_source(rec: TransformationRecord) -> None:
    """Record the user line that issued this call, when one is on the stack."""
    if not _source_stamp_enabled():
        return
    meta = rec.metadata if isinstance(rec.metadata, dict) else {}
    if not isinstance(rec.metadata, dict):
        rec.metadata = meta
    if meta.get("source_file") and meta.get("source_line"):
        return
    filename, lineno = _caller_source()
    if filename is None:
        return
    meta.setdefault("source_file", filename)
    meta.setdefault("source_line", lineno)


class BaseHookProvider(ABC):

    def __init__(self):
        self._tracker: Optional[UnifiedTracker] = None
        self._originals: Dict[str, Any] = {}

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable library name."""

    @property
    @abstractmethod
    def required_package(self) -> str:
        """Top-level import name for availability check."""

    @abstractmethod
    def install(self, tracker: UnifiedTracker) -> int:
        """Install hooks. Returns count of methods hooked."""

    @abstractmethod
    def uninstall(self) -> None:
        """Restore all original methods."""

    def list_targets(self) -> List[str]:
        """Return target names this provider would patch, without patching them."""
        return []

    def is_available(self) -> bool:
        try:
            __import__(self.required_package)
            return True
        except ImportError:
            return False

    def _save_original(self, obj: Any, attr_name: str) -> Any:
        key = f"{self._qualified_name(obj)}.{attr_name}"
        if key not in self._originals:
            self._originals[key] = getattr(obj, attr_name)
        return self._originals[key]

    def _restore_original(self, obj: Any, attr_name: str) -> None:
        key = f"{self._qualified_name(obj)}.{attr_name}"
        if key in self._originals:
            setattr(obj, attr_name, self._originals[key])

    def _make_record(self, **kwargs) -> TransformationRecord:
        kwargs.setdefault('library', self.name)
        return TransformationRecord(**kwargs)

    def _emit(self, rec: TransformationRecord) -> None:
        """Send a record to the shared tracker. Auto-fills content_hash."""
        if self._tracker is not None:
            # A pandas call made while a check signal is being measured is
            # the library's own, not a step of the user's pipeline.
            if measuring():
                return
            observed = getattr(rec, "_observed", None)
            if observed is not None:
                annotate_output(rec, observed)
                try:
                    delattr(rec, "_observed")
                except Exception:
                    pass
            _stamp_source(rec)
            if not rec.content_hash and rec.child_id:
                node = self._tracker.nodes.get(rec.child_id)
                if node and node.get('content_hash'):
                    rec.content_hash = node['content_hash']
            self._tracker.record(rec)

    def _get_or_assign(self, obj, **kwargs) -> str:
        if self._tracker is None:
            return ""
        return self._tracker.get_or_assign(obj, **kwargs)

    def _assign_new(self, obj, **kwargs) -> str:
        """A fresh lineage id, overwriting one pandas copied from the parent."""
        if self._tracker is None:
            return ""
        return self._tracker.assign_id(obj, **kwargs)

    def _get_id(self, obj) -> Optional[str]:
        if self._tracker is None:
            return None
        return self._tracker.get_id(obj)

    @staticmethod
    def _qualified_name(obj) -> str:
        if hasattr(obj, '__module__') and hasattr(obj, '__qualname__'):
            return f"{obj.__module__}.{obj.__qualname__}"
        if hasattr(obj, '__name__'):
            return obj.__name__
        return type(obj).__name__

    @staticmethod
    def _timed(fn, *args, **kwargs):
        t0 = time.perf_counter()
        result = fn(*args, **kwargs)
        duration_ms = (time.perf_counter() - t0) * 1000
        return result, duration_ms

    @staticmethod
    def _safe_params(params: Dict) -> Dict:
        safe = {}
        for k, v in params.items():
            if v is None:
                safe[k] = None
                continue
            try:
                json.dumps(v)
                safe[k] = v
            except (TypeError, ValueError):
                safe[k] = str(v)[:200]
        return redact_params(safe)

    @staticmethod
    def _col_diff(parent_cols, child_cols):
        if parent_cols is None or child_cols is None:
            return None, None
        p = set(str(c) for c in parent_cols)
        c = set(str(c) for c in child_cols)
        added = sorted(c - p) or None
        removed = sorted(p - c) or None
        return added, removed

    @staticmethod
    def _cols(obj):
        """Column names of a DataFrame-like object as strings, or None.

        Used to populate ``TransformationRecord.input_columns`` /
        ``output_columns`` so the analyzer can compare column *sets*
        between runs, not just column counts.
        """
        cols = getattr(obj, 'columns', None)
        if cols is None:
            return None
        try:
            return [str(c) for c in cols]
        except Exception:
            return None
