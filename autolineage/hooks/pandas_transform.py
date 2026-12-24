"""Pandas DataFrame transformation hook provider. 30+ methods."""

import linecache
import sys
from functools import wraps
from typing import Dict, Any, Callable, Optional
from ..privacy import redact_enabled, source_text_enabled
from . import (
    BaseHookProvider, _ThreadState, _is_library_frame, _library_worker_thread,
    _skip_library_caller, _source_stamp_enabled,
)


def _direct_caller():
    """Frame that called the function which called us.

    Both helpers below are invoked directly by a hook, so this is the
    hook's caller: getframe(0) is this function, getframe(1) is the
    helper, and that helper's f_back is the hook. One more f_back is
    the code that invoked the hook.
    """
    helper = sys._getframe(1)
    hook = helper.f_back
    if hook is None:
        return None
    return hook.f_back


def _called_from_library() -> bool:
    frame = _direct_caller()
    if frame is None:
        return True
    return _is_library_frame(frame.f_code.co_filename)


def _user_source_line() -> Optional[str]:
    if not _source_stamp_enabled():
        return None
    frame = _direct_caller()
    if frame is None:
        return None
    if _is_library_frame(frame.f_code.co_filename):
        return None
    line = linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()
    return line[:300] if line else None


def _mapper_name(arg) -> str:
    if redact_enabled():
        if isinstance(arg, dict):
            return f"<redacted dict len={len(arg)}>"
        if isinstance(arg, (list, tuple)):
            return f"<redacted list len={len(arg)}>"
    if isinstance(arg, dict):
        items = list(arg.items())[:8]
        text = str(dict(items))
        if len(arg) > 8:
            text = text[:-1] + ", ...}"
        return text[:200]
    name = getattr(arg, "__name__", None)
    if name:
        return str(name)[:80]
    return str(arg)[:80]

_TRANSFORM_METHODS: Dict[str, Optional[Callable]] = {
    'dropna': lambda a, kw: {'axis': kw.get('axis', 0), 'how': kw.get('how', 'any'), 'subset': kw.get('subset')},
    'fillna': lambda a, kw: {'value': str(a[0])[:100] if a else str(kw.get('value', ''))[:100]},
    'drop': lambda a, kw: {'labels': kw.get('labels') or (list(a[0]) if a and hasattr(a[0], '__iter__') else (a[0] if a else None)), 'axis': kw.get('axis', 0)},
    'drop_duplicates': lambda a, kw: {'subset': kw.get('subset'), 'keep': kw.get('keep', 'first')},
    'rename': lambda a, kw: {'columns': kw.get('columns')},
    'astype': lambda a, kw: {'dtype': str(a[0])[:200] if a else str(kw.get('dtype'))[:200]},
    'sort_values': lambda a, kw: {'by': a[0] if a else kw.get('by')},
    'reset_index': lambda a, kw: {'drop': kw.get('drop', False)},
    'set_index': lambda a, kw: {'keys': a[0] if a else kw.get('keys')},
    'query': lambda a, kw: {'expr': a[0] if a else kw.get('expr')},
    'assign': lambda a, kw: {'new_columns': list(kw.keys())},
    'pivot_table': lambda a, kw: {'values': kw.get('values'), 'index': kw.get('index'), 'columns': kw.get('columns')},
    'melt': lambda a, kw: {'id_vars': kw.get('id_vars'), 'value_vars': kw.get('value_vars')},
    'explode': lambda a, kw: {'column': a[0] if a else kw.get('column')},
    'clip': lambda a, kw: {'lower': kw.get('lower'), 'upper': kw.get('upper')},
    'replace': lambda a, kw: {'to_replace': str(a[0])[:100] if a else str(kw.get('to_replace'))[:100]},
    'apply': lambda a, kw: {'func': getattr(a[0], '__name__', str(a[0])[:80]) if a else 'unknown'},
    'sample': lambda a, kw: {'n': kw.get('n'), 'frac': kw.get('frac')},
    'head': lambda a, kw: {'n': a[0] if a else kw.get('n', 5)},
    'tail': lambda a, kw: {'n': a[0] if a else kw.get('n', 5)},
    'nlargest': lambda a, kw: {'n': a[0] if a else kw.get('n'), 'columns': a[1] if len(a) > 1 else kw.get('columns')},
}

_GROUPBY_AGG_METHODS = [
    'sum', 'mean', 'median', 'std', 'var', 'min', 'max',
    'count', 'first', 'last', 'agg', 'aggregate', 'apply', 'transform',
]


class PandasTransformHooks(BaseHookProvider):
    name = "pandas-transforms"
    required_package = "pandas"

    def __init__(self):
        super().__init__()
        # Depth counter to block nested pandas ops
        # (e.g. drop_duplicates calls __getitem__ internally). It is kept
        # per thread: one shared counter drops concurrent calls.
        self._state = _ThreadState()

    @property
    def _hook_depth(self) -> int:
        return self._state.hook_depth

    @_hook_depth.setter
    def _hook_depth(self, value: int) -> None:
        self._state.hook_depth = value

    def _nested(self) -> bool:
        """True when this call is an internal of another recorded call."""
        return self._state.hook_depth >= 1 or _library_worker_thread()

    def list_targets(self) -> list[str]:
        import pandas as pd
        from pandas.core.groupby import DataFrameGroupBy, SeriesGroupBy

        targets = []
        for method_name in _TRANSFORM_METHODS:
            if hasattr(pd.DataFrame, method_name):
                targets.append(f"pandas.DataFrame.{method_name}")
        if hasattr(pd.DataFrame, 'merge'):
            targets.append("pandas.DataFrame.merge")
        targets.extend(["pandas.merge", "pandas.concat", "pandas.get_dummies"])
        for fn_name in ('to_datetime', 'to_numeric'):
            if hasattr(pd, fn_name):
                targets.append(f"pandas.{fn_name}")
        targets.append("pandas.DataFrame.groupby")
        for agg_method in _GROUPBY_AGG_METHODS:
            for cls in (DataFrameGroupBy, SeriesGroupBy):
                if hasattr(cls, agg_method):
                    targets.append(f"pandas.core.groupby.{cls.__name__}.{agg_method}")
        targets.extend([
            "pandas.DataFrame.__getitem__",
            "pandas.DataFrame.__setitem__",
            "pandas.Series.map",
            "pandas.Series.astype",
        ])
        return targets

    def install(self, tracker) -> int:
        import pandas as pd
        from pandas.core.groupby import DataFrameGroupBy, SeriesGroupBy
        self._tracker = tracker
        count = 0

        for method_name, param_extractor in _TRANSFORM_METHODS.items():
            if not hasattr(pd.DataFrame, method_name):
                continue
            orig = self._save_original(pd.DataFrame, method_name)
            setattr(pd.DataFrame, method_name, self._make_transform_hook(method_name, orig, param_extractor))
            count += 1

        if hasattr(pd.DataFrame, 'merge'):
            orig = self._save_original(pd.DataFrame, 'merge')
            setattr(pd.DataFrame, 'merge', self._make_merge_hook(orig))
            count += 1

        self._originals['pd.merge'] = pd.merge
        pd.merge = self._make_merge_hook(pd.merge)
        count += 1

        merge_operation = self._merge_operation()
        if merge_operation is not None:
            orig = self._save_original(merge_operation, '_get_join_info')
            merge_operation._get_join_info = self._make_join_info_hook(orig)

        self._originals['pd.concat'] = pd.concat
        pd.concat = self._make_concat_hook(pd.concat)
        count += 1

        # pd.get_dummies is a module-level function, not a DataFrame
        # method. Encoding bugs (one-hot on a high-cardinality id column,
        # a label column that never got dropped) first become visible in
        # the column set it produces, so it needs its own record rather
        # than surfacing one step downstream.
        self._originals['pd.get_dummies'] = pd.get_dummies
        pd.get_dummies = self._make_get_dummies_hook(pd.get_dummies)
        count += 1

        for fn_name in ('to_datetime', 'to_numeric'):
            if not hasattr(pd, fn_name):
                continue
            orig = self._save_original(pd, fn_name)
            setattr(pd, fn_name, self._make_coerce_hook(fn_name, orig))
            count += 1

        orig_gb = self._save_original(pd.DataFrame, 'groupby')
        setattr(pd.DataFrame, 'groupby', self._make_groupby_hook(orig_gb))
        count += 1

        for agg_method in _GROUPBY_AGG_METHODS:
            for cls in [DataFrameGroupBy, SeriesGroupBy]:
                if not hasattr(cls, agg_method):
                    continue
                key = f"{cls.__name__}.{agg_method}"
                if key not in self._originals:
                    self._originals[key] = getattr(cls, agg_method)
                setattr(cls, agg_method, self._make_groupby_agg_hook(agg_method, self._originals[key]))
                count += 1

        orig_gi = self._save_original(pd.DataFrame, '__getitem__')
        setattr(pd.DataFrame, '__getitem__', self._make_getitem_hook(orig_gi))
        count += 1

        orig_si = self._save_original(pd.DataFrame, '__setitem__')
        setattr(pd.DataFrame, '__setitem__', self._make_setitem_hook(orig_si))
        count += 1

        orig_map = self._save_original(pd.Series, 'map')
        setattr(pd.Series, 'map', self._make_series_map_hook(orig_map))
        count += 1

        orig_astype = self._save_original(pd.Series, 'astype')
        setattr(pd.Series, 'astype', self._make_series_astype_hook(orig_astype))
        count += 1

        return count

    def uninstall(self) -> None:
        import pandas as pd
        from pandas.core.groupby import DataFrameGroupBy, SeriesGroupBy

        for method_name in _TRANSFORM_METHODS:
            self._restore_original(pd.DataFrame, method_name)
        self._restore_original(pd.DataFrame, 'merge')
        self._restore_original(pd.DataFrame, 'groupby')
        self._restore_original(pd.DataFrame, '__getitem__')
        self._restore_original(pd.DataFrame, '__setitem__')
        self._restore_original(pd.Series, 'map')
        self._restore_original(pd.Series, 'astype')
        if 'pd.merge' in self._originals:
            pd.merge = self._originals['pd.merge']
        merge_operation = self._merge_operation()
        if merge_operation is not None:
            self._restore_original(merge_operation, '_get_join_info')
        if 'pd.concat' in self._originals:
            pd.concat = self._originals['pd.concat']
        if 'pd.get_dummies' in self._originals:
            pd.get_dummies = self._originals['pd.get_dummies']
        for fn_name in ('to_datetime', 'to_numeric'):
            self._restore_original(pd, fn_name)
        for agg_method in _GROUPBY_AGG_METHODS:
            for cls in [DataFrameGroupBy, SeriesGroupBy]:
                key = f"{cls.__name__}.{agg_method}"
                if key in self._originals:
                    setattr(cls, agg_method, self._originals[key])
        self._originals.clear()

    def _make_transform_hook(self, method_name, orig_fn, param_extractor):
        provider = self

        @wraps(orig_fn)
        def hooked(self_df, *args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(self_df, *args, **kwargs)
            provider._hook_depth += 1
            rows_before = len(self_df) if hasattr(self_df, '__len__') else None
            cols_before = provider._cols(self_df)
            shape_before = tuple(self_df.shape) if hasattr(self_df, 'shape') else None
            inplace = bool(kwargs.get('inplace'))
            # Read the id before an in-place call. Afterwards the frame
            # carries the child id, and the parent id would be lost.
            parent_lid = provider._get_or_assign(self_df, source="untracked") if inplace else None
            try:
                result, duration = provider._timed(orig_fn, self_df, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if isinstance(result, (pd.DataFrame, pd.Series)):
                target = result
            elif inplace and isinstance(self_df, pd.DataFrame):
                # inplace=True returns None and mutates the frame in place.
                target = self_df
            else:
                return result
            if parent_lid is None:
                parent_lid = provider._get_or_assign(self_df, source="untracked")
            child_lid = provider._assign_new(target, source=method_name)
            params = {}
            if param_extractor:
                try:
                    params = param_extractor(args, kwargs)
                except Exception:
                    pass
            if inplace:
                params = {**params, 'inplace': True}
            added, removed = provider._col_diff(cols_before, provider._cols(target))
            rec = provider._make_record(
                category="transform", operation=method_name,
                parent_ids=[parent_lid], child_id=child_lid,
                parameters=provider._safe_params(params),
                input_shape=shape_before,
                output_shape=tuple(target.shape) if hasattr(target, 'shape') else None,
                input_columns=cols_before,
                output_columns=provider._cols(target),
                columns_added=added, columns_removed=removed,
                rows_before=rows_before,
                rows_after=len(target) if hasattr(target, '__len__') else None,
                duration_ms=duration)
            rec._observed = target
            provider._emit(rec)
            return result
        return hooked

    def _make_coerce_hook(self, fn_name, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(arg, *args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(arg, *args, **kwargs)
            provider._hook_depth += 1
            try:
                result, duration = provider._timed(orig_fn, arg, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import numpy as np
            import pandas as pd
            framed = isinstance(result, (pd.Series, pd.DataFrame))
            # A list, tuple, Index or array comes back as an Index or an
            # array. It is recorded too, without a graph node: the values
            # are what the null-rate check reads.
            if not framed and not (
                    isinstance(result, (pd.Index, np.ndarray))
                    and getattr(result, 'ndim', 0) >= 1):
                return result
            parent_ids = []
            rows_before = None
            input_shape = None
            if isinstance(arg, (pd.Series, pd.DataFrame)):
                parent_ids.append(provider._get_or_assign(arg, source="untracked"))
                rows_before = len(arg)
                input_shape = tuple(arg.shape) if hasattr(arg, 'shape') else None
            elif hasattr(arg, '__len__') and not isinstance(arg, (str, bytes)):
                rows_before = len(arg)
            child_lid = provider._assign_new(result, source=fn_name) if framed else ""
            rec = provider._make_record(
                category="transform", operation=fn_name,
                parent_ids=parent_ids, child_id=child_lid,
                parameters=provider._safe_params({'errors': kwargs.get('errors')}),
                input_shape=input_shape,
                output_shape=tuple(result.shape) if hasattr(result, 'shape') else None,
                rows_before=rows_before, rows_after=len(result),
                duration_ms=duration)
            rec._observed = result
            provider._emit(rec)
            return result
        return hooked

    def _make_get_dummies_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(data, *args, **kwargs):
            # Same reentrancy rule as the method hooks: get_dummies calls
            # concat / __getitem__ / drop internally, and those must not
            # become separate top-level records.
            if provider._nested() or _skip_library_caller():
                return orig_fn(data, *args, **kwargs)
            provider._hook_depth += 1
            try:
                result, duration = provider._timed(orig_fn, data, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if isinstance(result, pd.DataFrame) and isinstance(data, (pd.DataFrame, pd.Series)):
                parent_lid = provider._get_or_assign(data, source="untracked")
                child_lid = provider._assign_new(result, source="get_dummies")
                input_cols = provider._cols(data)
                if input_cols is None and isinstance(data, pd.Series):
                    input_cols = [str(data.name)] if data.name is not None else None
                added, removed = provider._col_diff(input_cols, result.columns)
                columns = kwargs.get('columns')
                try:
                    columns = list(columns) if columns is not None else None
                except TypeError:
                    columns = str(columns)
                params = {
                    'columns': columns,
                    'prefix': kwargs.get('prefix'),
                    'drop_first': kwargs.get('drop_first', False),
                    'dummy_na': kwargs.get('dummy_na', False),
                    'dtype': str(kwargs['dtype']) if 'dtype' in kwargs else None,
                    'n_dummy_columns': len(added) if added else 0,
                }
                in_shape = tuple(data.shape) if hasattr(data, 'shape') else None
                rec = provider._make_record(
                    category="transform", operation="get_dummies",
                    parent_ids=[parent_lid], child_id=child_lid,
                    parameters=provider._safe_params(params),
                    input_shape=in_shape, output_shape=tuple(result.shape),
                    input_columns=input_cols, output_columns=provider._cols(result),
                    columns_added=added, columns_removed=removed,
                    rows_before=len(data), rows_after=len(result), duration_ms=duration)
                provider._emit(rec)
            return result
        return hooked

    @staticmethod
    def _merge_operation():
        try:
            from pandas.core.reshape.merge import _MergeOperation
        except ImportError:
            return None
        return _MergeOperation if hasattr(_MergeOperation, '_get_join_info') else None

    def _make_join_info_hook(self, orig_fn):
        @wraps(orig_fn)
        def hooked(merge, *args, **kwargs):
            info = orig_fn(merge, *args, **kwargs)
            observation = getattr(self._state, 'merge_observation', None)
            if observation is not None:
                # Reuse the real join's position indexers, without rejoining data
                # or retaining any keys. Anti-joins intentionally omit matches.
                observation.append(self._merge_row_counts(merge, info))
            return info
        return hooked

    @staticmethod
    def _merge_row_counts(merge, info):
        import numpy as np

        if getattr(merge, 'anti_join', None) or getattr(merge, 'how', '') in ('left_anti', 'right_anti'):
            return {}
        try:
            _, left_indexer, right_indexer = info
            left_size = len(merge.left)
            if left_indexer is None:
                matched_rows = left_size if right_indexer is None else int(np.count_nonzero(right_indexer >= 0))
                matched_pairs = matched_rows
            else:
                matched = left_indexer >= 0
                if right_indexer is not None:
                    matched &= right_indexer >= 0
                matched_pairs = int(np.count_nonzero(matched))
                present = np.zeros(left_size, dtype=bool)
                if matched_pairs:
                    positions = left_indexer if matched_pairs == len(left_indexer) else left_indexer[matched]
                    present[positions] = True
                matched_rows = int(np.count_nonzero(present))
        except (AttributeError, IndexError, MemoryError, TypeError, ValueError):
            # Leave the result alone if pandas changes the private indexer
            # interface or the extra memory for diagnostics is unavailable.
            return {}
        return {
            'merge_unmatched_left_rows': left_size - matched_rows,
            'merge_duplicated_left_rows': matched_pairs - matched_rows,
        }

    def _make_merge_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(*args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(*args, **kwargs)
            provider._hook_depth += 1
            observation = []
            provider._state.merge_observation = observation
            try:
                result, duration = provider._timed(orig_fn, *args, **kwargs)
            finally:
                provider._state.merge_observation = None
                provider._hook_depth -= 1
            import pandas as pd
            if isinstance(result, pd.DataFrame):
                left = args[0] if len(args) > 0 else kwargs.get('left')
                right = args[1] if len(args) > 1 else kwargs.get('right')
                parent_ids = []
                if isinstance(left, pd.DataFrame):
                    parent_ids.append(provider._get_or_assign(left, source="untracked"))
                if isinstance(right, pd.DataFrame):
                    parent_ids.append(provider._get_or_assign(right, source="untracked"))
                child_lid = provider._assign_new(result, source="merge")
                params = {k: kwargs[k] for k in ('on', 'how', 'left_on', 'right_on') if k in kwargs}
                left_cols = provider._cols(left)
                added, removed = provider._col_diff(left_cols, result.columns)
                rec = provider._make_record(
                    category="transform", operation="merge",
                    parent_ids=parent_ids, child_id=child_lid,
                    metadata=observation[0] if len(observation) == 1 else {},
                    parameters=provider._safe_params(params),
                    input_shape=tuple(left.shape) if hasattr(left, 'shape') else None,
                    output_shape=tuple(result.shape),
                    input_columns=left_cols, output_columns=provider._cols(result),
                    columns_added=added, columns_removed=removed,
                    rows_before=len(left) if hasattr(left, '__len__') else None,
                    rows_after=len(result), duration_ms=duration)
                rec._observed = result
                provider._emit(rec)
            return result
        return hooked

    def _make_concat_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(objs, *args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(objs, *args, **kwargs)
            provider._hook_depth += 1
            try:
                result, duration = provider._timed(orig_fn, objs, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if isinstance(result, pd.DataFrame):
                parent_ids = []
                n_inputs = 0
                for obj in (objs.values() if isinstance(objs, dict) else objs):
                    n_inputs += 1
                    if isinstance(obj, pd.DataFrame):
                        parent_ids.append(provider._get_or_assign(obj, source="untracked"))
                child_lid = provider._assign_new(result, source="concat")
                rec = provider._make_record(
                    category="transform", operation="concat",
                    parent_ids=parent_ids, child_id=child_lid,
                    parameters={'n_inputs': n_inputs, 'axis': kwargs.get('axis', 0)},
                    output_shape=tuple(result.shape),
                    output_columns=provider._cols(result),
                    rows_after=len(result), duration_ms=duration)
                provider._emit(rec)
            return result
        return hooked

    def _make_groupby_hook(self, orig_fn):
        @wraps(orig_fn)
        def hooked(self_df, *args, **kwargs):
            result = orig_fn(self_df, *args, **kwargs)
            try:
                result._autolineage_parent = self_df
            except Exception:
                pass
            return result
        return hooked

    def _make_groupby_agg_hook(self, agg_name, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(self_gb, *args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(self_gb, *args, **kwargs)
            result, duration = provider._timed(orig_fn, self_gb, *args, **kwargs)
            import pandas as pd
            target = result
            if not isinstance(result, (pd.DataFrame, pd.Series)):
                return result
            if isinstance(target, (pd.DataFrame, pd.Series)):
                parent_df = getattr(self_gb, '_autolineage_parent', None)
                parent_lid = ""
                if parent_df is not None:
                    parent_lid = provider._get_or_assign(parent_df, source="untracked")
                child_lid = provider._assign_new(target, source=f"groupby.{agg_name}")
                by_keys = getattr(self_gb, 'keys', None)
                rec = provider._make_record(
                    category="transform", operation=f"groupby.{agg_name}",
                    parent_ids=[parent_lid] if parent_lid else [],
                    child_id=child_lid,
                    parameters=provider._safe_params({'by': by_keys, 'agg': agg_name}),
                    input_shape=tuple(parent_df.shape) if parent_df is not None else None,
                    output_shape=tuple(target.shape),
                    input_columns=provider._cols(parent_df) if parent_df is not None else None,
                    output_columns=provider._cols(target),
                    rows_before=len(parent_df) if parent_df is not None else None,
                    rows_after=len(target), duration_ms=duration)
                provider._emit(rec)
            return result
        return hooked

    def _make_getitem_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(self_df, key):
            if provider._nested() or _skip_library_caller():
                return orig_fn(self_df, key)
            provider._hook_depth += 1
            try:
                result = orig_fn(self_df, key)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if isinstance(result, pd.DataFrame):
                parent_lid = provider._get_or_assign(self_df, source="untracked")
                child_lid = provider._assign_new(result, source="select")
                added, removed = provider._col_diff(self_df.columns, result.columns)
                is_select = isinstance(key, (list, pd.Index))
                params = {}
                if not is_select:
                    expr = _user_source_line() if source_text_enabled() else None
                    if not expr:
                        try:
                            if isinstance(key, pd.Series) and str(key.dtype) == 'bool':
                                expr = f"boolean mask, {int(key.sum())} of {len(key)} rows"
                        except Exception:
                            expr = None
                    if expr:
                        params['expr'] = expr
                rec = provider._make_record(
                    category="transform",
                    operation="select" if is_select else "filter",
                    parent_ids=[parent_lid], child_id=child_lid,
                    parameters=provider._safe_params(params),
                    input_shape=tuple(self_df.shape), output_shape=tuple(result.shape),
                    input_columns=provider._cols(self_df), output_columns=provider._cols(result),
                    columns_added=added, columns_removed=removed,
                    rows_before=len(self_df), rows_after=len(result))
                rec._observed = result
                provider._emit(rec)
            return result
        return hooked

    def _make_setitem_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(self_df, key, value):
            if provider._nested() or not isinstance(key, str) or _skip_library_caller():
                return orig_fn(self_df, key, value)
            parent_lid = provider._get_or_assign(self_df, source="untracked")
            provider._hook_depth += 1
            rows_before = len(self_df)
            cols_before = provider._cols(self_df)
            shape_before = tuple(self_df.shape)
            try:
                result = orig_fn(self_df, key, value)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if not isinstance(self_df, pd.DataFrame):
                return result
            child_lid = provider._assign_new(self_df, source="assign")
            added, removed = provider._col_diff(cols_before, provider._cols(self_df))
            rec = provider._make_record(
                category="transform", operation="assign",
                parent_ids=[parent_lid], child_id=child_lid,
                parameters=provider._safe_params({'column': key}),
                input_shape=shape_before, output_shape=tuple(self_df.shape),
                input_columns=cols_before, output_columns=provider._cols(self_df),
                columns_added=added, columns_removed=removed,
                rows_before=rows_before, rows_after=len(self_df))
            rec._observed = self_df
            provider._emit(rec)
            return result
        return hooked

    def _make_series_astype_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(self_s, *args, **kwargs):
            # pandas casts series internally all the time. Only a cast the
            # user's own code issued is a step of the pipeline.
            if provider._nested() or _skip_library_caller():
                return orig_fn(self_s, *args, **kwargs)
            provider._hook_depth += 1
            try:
                result, duration = provider._timed(orig_fn, self_s, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if not isinstance(result, pd.Series):
                return result
            parent_lid = provider._get_or_assign(self_s, source="untracked")
            child_lid = provider._assign_new(result, source="astype")
            dtype = args[0] if args else kwargs.get('dtype')
            rec = provider._make_record(
                category="transform", operation="astype",
                parent_ids=[parent_lid], child_id=child_lid,
                parameters=provider._safe_params({
                    'dtype': str(dtype)[:200],
                    'column': None if self_s.name is None else str(self_s.name),
                }),
                input_shape=(len(self_s),), output_shape=(len(result),),
                rows_before=len(self_s), rows_after=len(result),
                duration_ms=duration)
            rec._observed = result
            provider._emit(rec)
            return result
        return hooked

    def _make_series_map_hook(self, orig_fn):
        provider = self

        @wraps(orig_fn)
        def hooked(self_s, arg, *args, **kwargs):
            if provider._nested() or _skip_library_caller():
                return orig_fn(self_s, arg, *args, **kwargs)
            provider._hook_depth += 1
            try:
                result, duration = provider._timed(orig_fn, self_s, arg, *args, **kwargs)
            finally:
                provider._hook_depth -= 1
            import pandas as pd
            if not isinstance(result, pd.Series):
                return result
            parent_lid = provider._get_or_assign(self_s, source="untracked")
            child_lid = provider._assign_new(result, source="map")
            rec = provider._make_record(
                category="transform", operation="map",
                parent_ids=[parent_lid], child_id=child_lid,
                parameters=provider._safe_params({
                    'func': _mapper_name(arg),
                    'column': None if self_s.name is None else str(self_s.name),
                }),
                input_shape=(len(self_s),), output_shape=(len(result),),
                rows_before=len(self_s), rows_after=len(result),
                duration_ms=duration)
            provider._emit(rec)
            return result
        return hooked
