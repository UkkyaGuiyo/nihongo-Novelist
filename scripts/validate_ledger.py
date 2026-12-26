#!/usr/bin/env python3
"""作品台帳 (ledger.json) の読み取り専用バリデータ。

CLI:
    python validate_ledger.py ledger.json [--base PREVIOUS] [--through N] [--final] [--json]
"""

from __future__ import annotations

import argparse
from collections import deque
import json
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

SCHEMA_VERSION = 1
MAX_INT = 9007199254740991
ID_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,39}$")

VALID_KINDS = frozenset({"fact", "mind", "thread", "close", "decision"})
VALID_FORMS = frozenset({"event", "state"})
VALID_MODES = frozenset({"knows", "mistaken", "unaware"})
VALID_ROLES = frozenset({"promise", "texture"})
VALID_OUTCOMES = frozenset({"paid", "released"})

CODE_ORDER = {
    "IO": 0,
    "E01": 1,
    "E02": 2,
    "E03": 3,
    "E04": 4,
    "E05": 5,
    "E06": 6,
    "E07": 7,
    "E08": 8,
    "W01": 9,
    "W02": 10,
    "W03": 11,
}


class _NonFinite:
    """JSON 内の NaN / Infinity / -Infinity を保持するセンチネル。"""

    def __init__(self, token: str) -> None:
        self.token = token


def _is_valid_int(val: Any) -> bool:
    return type(val) is int and 0 <= val <= MAX_INT


def _is_valid_str(val: Any) -> bool:
    return isinstance(val, str) and len(val) > 0 and val.strip() == val


def _is_valid_id(val: Any) -> bool:
    return isinstance(val, str) and ID_RE.fullmatch(val) is not None


def _json_pointer(*parts: Any) -> str:
    if not parts:
        return ""
    return "/" + "/".join(
        str(p).replace("~", "~0").replace("/", "~1") for p in parts
    )


def _make_issue(
    level: str,
    code: str,
    path: str,
    ids: Optional[List[str]],
    message: str,
) -> Dict[str, Any]:
    unique_ids = sorted(set(ids)) if ids else []
    return {
        "level": level,
        "code": code,
        "path": path,
        "ids": unique_ids,
        "message": message,
    }


def _path_sort_index(path: str) -> int:
    if path.startswith("/log/"):
        rest = path[5:]
        head = rest.split("/", 1)[0]
        if head.isdigit():
            return int(head)
    return -1


def _sort_issues(issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        issues,
        key=lambda item: (
            _path_sort_index(item["path"]),
            CODE_ORDER.get(item["code"], 999),
            tuple(item["ids"]),
            item["path"],
            item["message"],
        ),
    )


def _load_json_strict(
    file_path: str,
    label: str,
) -> Tuple[Optional[Any], List[Dict[str, Any]], bool]:
    """ファイルを UTF-8 かつ重複キー・非有限数禁止で読み込む。

    Returns:
        (data, issues, is_io_error)
    """
    issues: List[Dict[str, Any]] = []
    try:
        with open(file_path, "rb") as fp:
            raw = fp.read()
    except OSError as exc:
        issues.append(
            _make_issue(
                "error",
                "IO",
                "",
                [],
                f"{label}を読み込めません: {exc.strerror or type(exc).__name__}",
            )
        )
        return None, issues, True

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        issues.append(
            _make_issue(
                "error",
                "E01",
                "",
                [],
                f"{label}は有効な UTF-8 ではありません",
            )
        )
        return None, issues, False

    dups_by_obj_id: Dict[int, List[str]] = {}

    def object_pairs_hook(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        obj: Dict[str, Any] = {}
        dup_keys: List[str] = []
        for k, v in pairs:
            if k in obj:
                dup_keys.append(k)
            obj[k] = v
        if dup_keys:
            dups_by_obj_id[id(obj)] = dup_keys
        return obj

    def parse_constant(token: str) -> _NonFinite:
        return _NonFinite(token)

    try:
        data = json.loads(
            text,
            object_pairs_hook=object_pairs_hook,
            parse_constant=parse_constant,
        )
    except json.JSONDecodeError as exc:
        issues.append(
            _make_issue(
                "error",
                "E01",
                "",
                [],
                f"{label}の JSON 文法が不正です（{exc.lineno}行目 {exc.colno}列目）",
            )
        )
        return None, issues, False

    def walk_syntax_issues(node: Any, path_parts: Tuple[Any, ...]) -> None:
        if isinstance(node, _NonFinite):
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer(*path_parts),
                    [],
                    f"非有限数 {node.token} は使用できません",
                )
            )
        elif isinstance(node, dict):
            for dup_key in dups_by_obj_id.get(id(node), ()):
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer(*path_parts, dup_key),
                        [],
                        f"オブジェクト内でキー '{dup_key}' が重複しています",
                    )
                )
            for k, v in node.items():
                walk_syntax_issues(v, path_parts + (k,))
        elif isinstance(node, list):
            for idx, v in enumerate(node):
                walk_syntax_issues(v, path_parts + (idx,))

    walk_syntax_issues(data, ())
    return data, issues, False


def _strict_equal(a: Any, b: Any) -> bool:
    """オブジェクトのキー順を無視し、配列順と値の型を区別して比較する。"""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def _validate_str_field(
    obj: Dict[str, Any],
    key: str,
    idx: int,
    row_ids: List[str],
    issues: List[Dict[str, Any]],
    *,
    required: bool = True,
) -> bool:
    if key not in obj:
        if required:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, key),
                    row_ids,
                    f"必須項目 '{key}' がありません",
                )
            )
        return False
    val = obj[key]
    if isinstance(val, _NonFinite):
        return False
    if not _is_valid_str(val):
        issues.append(
            _make_issue(
                "error",
                "E01",
                _json_pointer("log", idx, key),
                row_ids,
                f"項目 '{key}' は空でない・前後空白のない文字列である必要があります",
            )
        )
        return False
    return True


def _validate_int_field(
    obj: Dict[str, Any],
    key: str,
    idx: int,
    row_ids: List[str],
    issues: List[Dict[str, Any]],
    *,
    required: bool = True,
) -> bool:
    if key not in obj:
        if required:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, key),
                    row_ids,
                    f"必須項目 '{key}' がありません",
                )
            )
        return False
    val = obj[key]
    if isinstance(val, _NonFinite):
        return False
    if not _is_valid_int(val):
        issues.append(
            _make_issue(
                "error",
                "E01",
                _json_pointer("log", idx, key),
                row_ids,
                f"項目 '{key}' は 0 以上 {MAX_INT} 以下の整数である必要があります",
            )
        )
        return False
    return True


def _validate_id_list_field(
    obj: Dict[str, Any],
    key: str,
    idx: int,
    row_ids: List[str],
    issues: List[Dict[str, Any]],
    *,
    required: bool = True,
) -> Optional[List[str]]:
    if key not in obj:
        if required:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, key),
                    row_ids,
                    f"必須項目 '{key}' がありません",
                )
            )
        return None
    val = obj[key]
    if not isinstance(val, list):
        issues.append(
            _make_issue(
                "error",
                "E01",
                _json_pointer("log", idx, key),
                row_ids,
                f"項目 '{key}' は ID 文字列の配列である必要があります",
            )
        )
        return None
    result: List[str] = []
    ok = True
    for elem_idx, elem in enumerate(val):
        if isinstance(elem, _NonFinite):
            ok = False
            continue
        if not isinstance(elem, str):
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, key, elem_idx),
                    row_ids,
                    f"項目 '{key}' の要素は文字列である必要があります",
                )
            )
            ok = False
        else:
            result.append(elem)
    return result if ok else None


def _check_extra_keys(
    obj: Dict[str, Any],
    allowed: Set[str],
    idx: int,
    row_ids: List[str],
    issues: List[Dict[str, Any]],
) -> None:
    for key in obj:
        if key not in allowed:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, key),
                    row_ids,
                    f"未定義または禁止された項目 '{key}' があります",
                )
            )


def _validate_document(
    data: Any,
    through: Optional[int],
    is_final: bool,
    collect_warnings: bool,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, int]]]:
    """台帳データ全体を検査する。"""
    issues: List[Dict[str, Any]] = []

    if not isinstance(data, dict):
        issues.append(
            _make_issue(
                "error",
                "E01",
                "",
                [],
                "ルートは JSON オブジェクトである必要があります",
            )
        )
        return issues, None

    # ルートの項目検査 (E01)
    root_allowed = {"schema", "work", "log"}
    for key in data:
        if key not in root_allowed:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer(key),
                    [],
                    f"ルートに未定義の項目 '{key}' があります",
                )
            )

    if "schema" not in data:
        issues.append(
            _make_issue("error", "E01", "/schema", [], "必須項目 'schema' がありません")
        )
    elif type(data["schema"]) is not int or data["schema"] != SCHEMA_VERSION:
        issues.append(
            _make_issue(
                "error",
                "E01",
                "/schema",
                [],
                f"schema は整数 {SCHEMA_VERSION} である必要があります",
            )
        )

    if "work" not in data:
        issues.append(
            _make_issue("error", "E01", "/work", [], "必須項目 'work' がありません")
        )
    elif not _is_valid_str(data["work"]):
        issues.append(
            _make_issue(
                "error",
                "E01",
                "/work",
                [],
                "work は空でない・前後空白のない文字列である必要があります",
            )
        )

    if "log" not in data:
        issues.append(
            _make_issue("error", "E01", "/log", [], "必須項目 'log' がありません")
        )
        return issues, None

    log = data["log"]
    if not isinstance(log, list):
        issues.append(
            _make_issue("error", "E01", "/log", [], "log は配列である必要があります")
        )
        return issues, None

    # 1. 全行の形・ID形式・一意性 (E01, E02, 一部の E03/E06/E07)
    entries_by_id: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    row_id_by_idx: Dict[int, Optional[str]] = {}
    row_needs_by_idx: Dict[int, List[str]] = {}
    decision_arrays_by_idx: Dict[
        int, Tuple[Optional[List[str]], Optional[List[str]], Optional[List[str]]]
    ] = {}
    decision_evidence_ok_by_idx: Dict[int, bool] = {}

    for idx, row in enumerate(log):
        if not isinstance(row, dict):
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx),
                    [],
                    "log の各要素はオブジェクトである必要があります",
                )
            )
            row_id_by_idx[idx] = None
            continue

        raw_id = row.get("id")
        row_ids: List[str] = []
        valid_row_id: Optional[str] = None
        if "id" not in row:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, "id"),
                    [],
                    "必須項目 'id' がありません",
                )
            )
        elif isinstance(raw_id, _NonFinite):
            pass
        elif not isinstance(raw_id, str):
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, "id"),
                    [],
                    "項目 'id' は文字列である必要があります",
                )
            )
        elif not _is_valid_id(raw_id):
            issues.append(
                _make_issue(
                    "error",
                    "E02",
                    _json_pointer("log", idx, "id"),
                    [raw_id] if raw_id else [],
                    f"ID '{raw_id}' の形式が不正です（^[A-Z][A-Z0-9_-]{{1,39}}$）",
                )
            )
            row_ids = [raw_id] if raw_id else []
        else:
            row_ids = [raw_id]
            if raw_id in entries_by_id:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        _json_pointer("log", idx, "id"),
                        [raw_id],
                        f"ID '{raw_id}' が重複しています",
                    )
                )
            else:
                valid_row_id = raw_id
                entries_by_id[raw_id] = (idx, row)

        row_id_by_idx[idx] = valid_row_id

        if "kind" not in row:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, "kind"),
                    row_ids,
                    "必須項目 'kind' がありません",
                )
            )
            continue

        kind = row["kind"]
        if not isinstance(kind, str) or kind not in VALID_KINDS:
            issues.append(
                _make_issue(
                    "error",
                    "E01",
                    _json_pointer("log", idx, "kind"),
                    row_ids,
                    "項目 'kind' は fact / mind / thread / close / decision のいずれかである必要があります",
                )
            )
            continue

        if kind == "fact":
            _check_extra_keys(
                row,
                {"kind", "id", "source", "needs", "form", "key", "at", "value"},
                idx,
                row_ids,
                issues,
            )
            _validate_str_field(row, "source", idx, row_ids, issues)
            needs = _validate_id_list_field(
                row, "needs", idx, row_ids, issues, required=False
            )
            if needs is not None:
                row_needs_by_idx[idx] = needs
            if "form" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "form"),
                        row_ids,
                        "必須項目 'form' がありません",
                    )
                )
            elif not isinstance(row["form"], str) or row["form"] not in VALID_FORMS:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "form"),
                        row_ids,
                        "項目 'form' は event または state である必要があります",
                    )
                )
            _validate_str_field(row, "key", idx, row_ids, issues)
            _validate_int_field(row, "at", idx, row_ids, issues)
            _validate_str_field(row, "value", idx, row_ids, issues)

        elif kind == "mind":
            _check_extra_keys(
                row,
                {
                    "kind",
                    "id",
                    "source",
                    "needs",
                    "who",
                    "fact",
                    "at",
                    "mode",
                    "belief",
                    "basis",
                },
                idx,
                row_ids,
                issues,
            )
            _validate_str_field(row, "source", idx, row_ids, issues)
            needs = _validate_id_list_field(
                row, "needs", idx, row_ids, issues, required=False
            )
            if needs is not None:
                row_needs_by_idx[idx] = needs
            _validate_str_field(row, "who", idx, row_ids, issues)
            if "fact" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "fact"),
                        row_ids,
                        "必須項目 'fact' がありません",
                    )
                )
            elif not isinstance(row["fact"], _NonFinite) and not isinstance(
                row["fact"], str
            ):
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "fact"),
                        row_ids,
                        "項目 'fact' は文字列である必要があります",
                    )
                )
            _validate_int_field(row, "at", idx, row_ids, issues)
            mode = row.get("mode")
            if "mode" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "mode"),
                        row_ids,
                        "必須項目 'mode' がありません",
                    )
                )
            elif not isinstance(mode, str) or mode not in VALID_MODES:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "mode"),
                        row_ids,
                        "項目 'mode' は knows / mistaken / unaware のいずれかである必要があります",
                    )
                )
            else:
                # E06 を E01 より優先する
                if mode == "mistaken":
                    if "belief" not in row:
                        issues.append(
                            _make_issue(
                                "error",
                                "E06",
                                _json_pointer("log", idx, "belief"),
                                row_ids,
                                "mode が mistaken の場合は 'belief' が必須です",
                            )
                        )
                    else:
                        _validate_str_field(row, "belief", idx, row_ids, issues)
                else:
                    if "belief" in row:
                        issues.append(
                            _make_issue(
                                "error",
                                "E06",
                                _json_pointer("log", idx, "belief"),
                                row_ids,
                                f"mode が {mode} の場合は 'belief' を指定できません",
                            )
                        )
            _validate_str_field(row, "basis", idx, row_ids, issues)

        elif kind == "thread":
            _check_extra_keys(
                row,
                {
                    "kind",
                    "id",
                    "source",
                    "needs",
                    "role",
                    "order",
                    "cue",
                    "question",
                    "due",
                },
                idx,
                row_ids,
                issues,
            )
            _validate_str_field(row, "source", idx, row_ids, issues)
            needs = _validate_id_list_field(
                row, "needs", idx, row_ids, issues, required=False
            )
            if needs is not None:
                row_needs_by_idx[idx] = needs
            role = row.get("role")
            if "role" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "role"),
                        row_ids,
                        "必須項目 'role' がありません",
                    )
                )
            elif not isinstance(role, str) or role not in VALID_ROLES:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "role"),
                        row_ids,
                        "項目 'role' は promise または texture である必要があります",
                    )
                )
            order_ok = _validate_int_field(row, "order", idx, row_ids, issues)
            _validate_str_field(row, "cue", idx, row_ids, issues)

            if role == "promise":
                _validate_str_field(row, "question", idx, row_ids, issues)
                if "due" in row:
                    due_ok = _validate_int_field(
                        row, "due", idx, row_ids, issues, required=False
                    )
                    if due_ok and order_ok and row["due"] < row["order"]:
                        issues.append(
                            _make_issue(
                                "error",
                                "E07",
                                _json_pointer("log", idx, "due"),
                                row_ids,
                                "due は提示位置 order 以上である必要があります",
                            )
                        )
            elif role == "texture":
                # E07 を E01 より優先する
                if "question" in row:
                    issues.append(
                        _make_issue(
                            "error",
                            "E07",
                            _json_pointer("log", idx, "question"),
                            row_ids,
                            "role が texture の行に 'question' は指定できません",
                        )
                    )
                if "due" in row:
                    issues.append(
                        _make_issue(
                            "error",
                            "E07",
                            _json_pointer("log", idx, "due"),
                            row_ids,
                            "role が texture の行に 'due' は指定できません",
                        )
                    )

        elif kind == "close":
            _check_extra_keys(
                row,
                {"kind", "id", "source", "needs", "thread", "outcome", "order", "detail"},
                idx,
                row_ids,
                issues,
            )
            _validate_str_field(row, "source", idx, row_ids, issues)
            needs = _validate_id_list_field(
                row, "needs", idx, row_ids, issues, required=False
            )
            if needs is not None:
                row_needs_by_idx[idx] = needs
            if "thread" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "thread"),
                        row_ids,
                        "必須項目 'thread' がありません",
                    )
                )
            elif not isinstance(row["thread"], _NonFinite) and not isinstance(
                row["thread"], str
            ):
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "thread"),
                        row_ids,
                        "項目 'thread' は文字列である必要があります",
                    )
                )
            if "outcome" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "outcome"),
                        row_ids,
                        "必須項目 'outcome' がありません",
                    )
                )
            elif not isinstance(row["outcome"], str) or row["outcome"] not in VALID_OUTCOMES:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "outcome"),
                        row_ids,
                        "項目 'outcome' は paid または released である必要があります",
                    )
                )
            _validate_int_field(row, "order", idx, row_ids, issues)
            _validate_str_field(row, "detail", idx, row_ids, issues)

        elif kind == "decision":
            _check_extra_keys(
                row,
                {"kind", "id", "evidence", "approve", "reject", "retire"},
                idx,
                row_ids,
                issues,
            )
            ev_ok = True
            if "evidence" not in row:
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "evidence"),
                        row_ids,
                        "必須項目 'evidence' がありません",
                    )
                )
                ev_ok = False
            elif isinstance(row["evidence"], _NonFinite):
                ev_ok = False
            elif not isinstance(row["evidence"], str):
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "evidence"),
                        row_ids,
                        "項目 'evidence' は文字列である必要があります",
                    )
                )
                ev_ok = False
            elif row["evidence"].strip() == "":
                issues.append(
                    _make_issue(
                        "error",
                        "E03",
                        _json_pointer("log", idx, "evidence"),
                        row_ids,
                        "判断の evidence（根拠欄）が空です",
                    )
                )
                ev_ok = False
            elif row["evidence"] != row["evidence"].strip():
                issues.append(
                    _make_issue(
                        "error",
                        "E01",
                        _json_pointer("log", idx, "evidence"),
                        row_ids,
                        "項目 'evidence' に前後の余分な空白があります",
                    )
                )
                ev_ok = False

            decision_evidence_ok_by_idx[idx] = ev_ok
            app = _validate_id_list_field(row, "approve", idx, row_ids, issues)
            rej = _validate_id_list_field(row, "reject", idx, row_ids, issues)
            ret = _validate_id_list_field(row, "retire", idx, row_ids, issues)
            decision_arrays_by_idx[idx] = (app, rej, ret)

    # 2. 参照整合性 (E02) と静的意味規則 (E06, E07)
    deps_by_id: Dict[str, Set[str]] = {}

    for idx, row in enumerate(log):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        if kind not in VALID_KINDS or kind == "decision":
            continue

        row_id = row_id_by_idx.get(idx)
        row_ids = [row_id] if row_id else (
            [row["id"]] if isinstance(row.get("id"), str) and row["id"] else []
        )
        raw_id = row.get("id") if isinstance(row.get("id"), str) else None
        row_deps: Set[str] = set()

        # needs
        needs = row_needs_by_idx.get(idx, [])
        seen_needs: Set[str] = set()
        for n_idx, nid in enumerate(needs):
            n_path = _json_pointer("log", idx, "needs", n_idx)
            if nid in seen_needs:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids + [nid],
                        f"needs 内で ID '{nid}' が重複しています",
                    )
                )
                continue
            seen_needs.add(nid)
            if not _is_valid_id(nid):
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids + ([nid] if nid else []),
                        f"needs の ID '{nid}' の形式が不正です",
                    )
                )
                continue
            if raw_id is not None and nid == raw_id:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids,
                        "自分自身を needs に指定できません",
                    )
                )
                continue
            target = entries_by_id.get(nid)
            if target is None:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids + [nid],
                        f"needs の参照先 '{nid}' が見つかりません",
                    )
                )
                continue
            t_idx, t_row = target
            if t_row.get("kind") == "decision":
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids + [nid],
                        f"判断行 '{nid}' を needs の参照先にできません",
                    )
                )
                continue
            if t_idx > idx:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        n_path,
                        row_ids + [nid],
                        f"needs の参照先 '{nid}' はより前の行である必要があります",
                    )
                )
                continue
            row_deps.add(nid)

        # mind.fact + E06
        if kind == "mind" and isinstance(row.get("fact"), str):
            fid = row["fact"]
            f_path = _json_pointer("log", idx, "fact")
            if not _is_valid_id(fid):
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        f_path,
                        row_ids + ([fid] if fid else []),
                        f"fact の ID '{fid}' の形式が不正です",
                    )
                )
            elif raw_id is not None and fid == raw_id:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        f_path,
                        row_ids,
                        "自分自身を fact に指定できません",
                    )
                )
            else:
                target = entries_by_id.get(fid)
                if target is None:
                    issues.append(
                        _make_issue(
                            "error",
                            "E02",
                            f_path,
                            row_ids + [fid],
                            f"参照先の fact '{fid}' が見つかりません",
                        )
                    )
                else:
                    t_idx, t_row = target
                    if t_row.get("kind") != "fact":
                        issues.append(
                            _make_issue(
                                "error",
                                "E02",
                                f_path,
                                row_ids + [fid],
                                f"mind.fact の参照先 '{fid}' が fact 行ではありません",
                            )
                        )
                    elif t_idx > idx:
                        issues.append(
                            _make_issue(
                                "error",
                                "E02",
                                f_path,
                                row_ids + [fid],
                                f"mind.fact の参照先 '{fid}' はより前の行である必要があります",
                            )
                        )
                    else:
                        row_deps.add(fid)
                        # E06: 時点比較・誤認値比較
                        if _is_valid_int(row.get("at")) and _is_valid_int(
                            t_row.get("at")
                        ):
                            if row["at"] < t_row["at"]:
                                issues.append(
                                    _make_issue(
                                        "error",
                                        "E06",
                                        _json_pointer("log", idx, "at"),
                                        row_ids + [fid],
                                        f"認識の時点 at が対象 fact '{fid}' の時点より早いです",
                                    )
                                )
                        if (
                            row.get("mode") == "mistaken"
                            and _is_valid_str(row.get("belief"))
                            and _is_valid_str(t_row.get("value"))
                            and row["belief"] == t_row["value"]
                        ):
                            issues.append(
                                _make_issue(
                                    "error",
                                    "E06",
                                    _json_pointer("log", idx, "belief"),
                                    row_ids + [fid],
                                    f"誤認値 belief が対象 fact '{fid}' の事実値と一致しています",
                                )
                            )

        # close.thread + E07
        if kind == "close" and isinstance(row.get("thread"), str):
            tid = row["thread"]
            th_path = _json_pointer("log", idx, "thread")
            if not _is_valid_id(tid):
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        th_path,
                        row_ids + ([tid] if tid else []),
                        f"thread の ID '{tid}' の形式が不正です",
                    )
                )
            elif raw_id is not None and tid == raw_id:
                issues.append(
                    _make_issue(
                        "error",
                        "E02",
                        th_path,
                        row_ids,
                        "自分自身を thread に指定できません",
                    )
                )
            else:
                target = entries_by_id.get(tid)
                if target is None:
                    issues.append(
                        _make_issue(
                            "error",
                            "E02",
                            th_path,
                            row_ids + [tid],
                            f"参照先の thread '{tid}' が見つかりません",
                        )
                    )
                else:
                    t_idx, t_row = target
                    if t_row.get("kind") != "thread":
                        issues.append(
                            _make_issue(
                                "error",
                                "E02",
                                th_path,
                                row_ids + [tid],
                                f"close.thread の参照先 '{tid}' が thread 行ではありません",
                            )
                        )
                    elif t_idx > idx:
                        issues.append(
                            _make_issue(
                                "error",
                                "E02",
                                th_path,
                                row_ids + [tid],
                                f"close.thread の参照先 '{tid}' はより前の行である必要があります",
                            )
                        )
                    else:
                        row_deps.add(tid)
                        t_role = t_row.get("role")
                        if t_role == "texture":
                            issues.append(
                                _make_issue(
                                    "error",
                                    "E07",
                                    th_path,
                                    row_ids + [tid],
                                    f"texture の thread '{tid}' に結末 (close) を付けることはできません",
                                )
                            )
                        elif (
                            t_role == "promise"
                            and _is_valid_int(row.get("order"))
                            and _is_valid_int(t_row.get("order"))
                            and row["order"] < t_row["order"]
                        ):
                            issues.append(
                                _make_issue(
                                    "error",
                                    "E07",
                                    _json_pointer("log", idx, "order"),
                                    row_ids + [tid],
                                    f"結末の order が対象 thread '{tid}' の提示位置より早いです",
                                )
                            )

        if row_id is not None:
            deps_by_id[row_id] = row_deps

    # 3. 判断 (decision) の逐次適用 (E03, E04, E05, E07)
    state: Dict[str, str] = {}
    decision_stopped = False

    for idx, row in enumerate(log):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        if kind not in VALID_KINDS:
            continue

        row_id = row_id_by_idx.get(idx)
        row_ids = [row_id] if row_id else (
            [row["id"]] if isinstance(row.get("id"), str) and row["id"] else []
        )

        if kind != "decision":
            if row_id is not None:
                state[row_id] = "pending"
            continue

        if decision_stopped:
            continue

        app, rej, ret = decision_arrays_by_idx.get(idx, (None, None, None))
        ev_ok = decision_evidence_ok_by_idx.get(idx, False)
        dec_issues: List[Dict[str, Any]] = []

        if app is not None and rej is not None and ret is not None:
            if not app and not rej and not ret:
                dec_issues.append(
                    _make_issue(
                        "error",
                        "E03",
                        _json_pointer("log", idx),
                        row_ids,
                        "判断の approve / reject / retire がすべて空です",
                    )
                )

            seen_all: Dict[str, str] = {}
            for field_name, id_list in (
                ("approve", app),
                ("reject", rej),
                ("retire", ret),
            ):
                seen_local: Set[str] = set()
                for elem_idx, tid in enumerate(id_list):
                    t_path = _json_pointer("log", idx, field_name, elem_idx)
                    if tid in seen_local:
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"{field_name} 内で ID '{tid}' が重複しています",
                            )
                        )
                        continue
                    seen_local.add(tid)
                    if tid in seen_all:
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"ID '{tid}' が {seen_all[tid]} と {field_name} の両方に含まれています",
                            )
                        )
                        continue
                    seen_all[tid] = field_name

                    target = entries_by_id.get(tid)
                    if target is None:
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"判断対象 '{tid}' が存在しません",
                            )
                        )
                        continue
                    t_idx, t_row = target
                    if t_row.get("kind") == "decision":
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"判断行 '{tid}' を判断対象にすることはできません",
                            )
                        )
                        continue
                    if t_idx > idx:
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"判断対象 '{tid}' はこの判断より前に記録されている必要があります",
                            )
                        )
                        continue
                    cur = state.get(tid)
                    expected = "pending" if field_name in ("approve", "reject") else "confirmed"
                    if cur != expected:
                        dec_issues.append(
                            _make_issue(
                                "error",
                                "E03",
                                t_path,
                                row_ids + [tid],
                                f"'{tid}' は状態 '{cur}' から {field_name} できません（必要状態: {expected}）",
                            )
                        )

        if not ev_ok or app is None or rej is None or ret is None or dec_issues:
            issues.extend(dec_issues)
            decision_stopped = True
            continue

        # 一時状態へ一括適用
        next_state = dict(state)
        for tid in app:
            next_state[tid] = "confirmed"
        for tid in rej:
            next_state[tid] = "rejected"
        for tid in ret:
            next_state[tid] = "retired"

        confirmed_ids = sorted(
            [cid for cid, st in next_state.items() if st == "confirmed"],
            key=lambda cid: entries_by_id[cid][0],
        )
        confirmed_set = set(confirmed_ids)
        post_issues: List[Dict[str, Any]] = []

        # E04: 確定項目の依存先はすべて確定済みであること
        for cid in confirmed_ids:
            for dep_id in sorted(deps_by_id.get(cid, set())):
                if dep_id not in confirmed_set:
                    post_issues.append(
                        _make_issue(
                            "error",
                            "E04",
                            _json_pointer("log", idx),
                            row_ids + [cid, dep_id],
                            f"確定項目 '{cid}' の依存先 '{dep_id}' が確定状態ではありません（状態: {next_state.get(dep_id)}）",
                        )
                    )

        # E05: 事実キーの種別混在・出来事の多重確定・同時点の状態/認識の重複確定
        fact_forms_by_key: Dict[str, Dict[str, List[str]]] = {}
        event_facts_by_key: Dict[str, List[str]] = {}
        state_facts_by_key_at: Dict[Tuple[str, int], List[str]] = {}
        minds_by_key: Dict[Tuple[str, str, int], List[str]] = {}
        # E07: 同じ約束への結末の多重確定
        closes_by_thread: Dict[str, List[str]] = {}

        for cid in confirmed_ids:
            _, c_row = entries_by_id[cid]
            c_kind = c_row.get("kind")
            if c_kind == "fact":
                f_key = c_row.get("key")
                f_form = c_row.get("form")
                f_at = c_row.get("at")
                if _is_valid_str(f_key) and f_form in VALID_FORMS:
                    fact_forms_by_key.setdefault(f_key, {}).setdefault(
                        f_form, []
                    ).append(cid)
                    if f_form == "event":
                        event_facts_by_key.setdefault(f_key, []).append(cid)
                    elif f_form == "state" and _is_valid_int(f_at):
                        state_facts_by_key_at.setdefault((f_key, f_at), []).append(cid)
            elif c_kind == "mind":
                m_who = c_row.get("who")
                m_fact = c_row.get("fact")
                m_at = c_row.get("at")
                if (
                    _is_valid_str(m_who)
                    and isinstance(m_fact, str)
                    and _is_valid_int(m_at)
                ):
                    minds_by_key.setdefault((m_who, m_fact, m_at), []).append(cid)
            elif c_kind == "close":
                cl_thread = c_row.get("thread")
                if isinstance(cl_thread, str):
                    closes_by_thread.setdefault(cl_thread, []).append(cid)

        for f_key, form_map in sorted(fact_forms_by_key.items()):
            if len(form_map) > 1:
                all_ids = [i for ids_ in form_map.values() for i in ids_]
                post_issues.append(
                    _make_issue(
                        "error",
                        "E05",
                        _json_pointer("log", idx),
                        row_ids + all_ids,
                        f"事実キー '{f_key}' で event と state が混在しています",
                    )
                )

        for f_key, f_ids in sorted(event_facts_by_key.items()):
            if len(f_ids) > 1:
                post_issues.append(
                    _make_issue(
                        "error",
                        "E05",
                        _json_pointer("log", idx),
                        row_ids + f_ids,
                        f"出来事キー '{f_key}' が多重確定されています",
                    )
                )

        for (f_key, f_at), f_ids in sorted(state_facts_by_key_at.items()):
            if len(f_ids) > 1:
                post_issues.append(
                    _make_issue(
                        "error",
                        "E05",
                        _json_pointer("log", idx),
                        row_ids + f_ids,
                        f"状態キー '{f_key}' の時点 {f_at} が重複確定されています",
                    )
                )

        for (m_who, m_fact, m_at), m_ids in sorted(minds_by_key.items()):
            if len(m_ids) > 1:
                post_issues.append(
                    _make_issue(
                        "error",
                        "E05",
                        _json_pointer("log", idx),
                        row_ids + m_ids,
                        f"人物 '{m_who}' の事実 '{m_fact}' に対する時点 {m_at} の認識が重複確定されています",
                    )
                )

        for cl_thread, cl_ids in sorted(closes_by_thread.items()):
            if len(cl_ids) > 1:
                post_issues.append(
                    _make_issue(
                        "error",
                        "E07",
                        _json_pointer("log", idx),
                        row_ids + [cl_thread] + cl_ids,
                        f"約束 '{cl_thread}' に対する結末が多重確定されています",
                    )
                )

        if post_issues:
            issues.extend(post_issues)
            decision_stopped = True
            continue

        state = next_state

    has_errors = any(issue["level"] == "error" for issue in issues)
    if has_errors:
        return issues, None

    # 4. 件数集計（判断行を除く）
    counts = {
        "pending": 0,
        "confirmed": 0,
        "rejected": 0,
        "retired": 0,
        "open": 0,
        "paid": 0,
        "released": 0,
    }
    for st in state.values():
        if st in ("pending", "confirmed", "rejected", "retired"):
            counts[st] += 1

    # 読書範囲内の約束・結末
    confirmed_ids = sorted(
        [cid for cid, st in state.items() if st == "confirmed"],
        key=lambda cid: entries_by_id[cid][0],
    )
    in_range_closes: Dict[str, str] = {}
    for cid in confirmed_ids:
        _, c_row = entries_by_id[cid]
        if c_row.get("kind") == "close":
            if through is None or c_row["order"] <= through:
                in_range_closes[c_row["thread"]] = c_row["outcome"]

    open_promises: List[Tuple[int, str, Dict[str, Any]]] = []
    for cid in confirmed_ids:
        c_idx, c_row = entries_by_id[cid]
        if c_row.get("kind") == "thread" and c_row.get("role") == "promise":
            if through is None or c_row["order"] <= through:
                outcome = in_range_closes.get(cid)
                if outcome == "paid":
                    counts["paid"] += 1
                elif outcome == "released":
                    counts["released"] += 1
                else:
                    counts["open"] += 1
                    open_promises.append((c_idx, cid, c_row))

    # 5. 注意 (W01, W02, W03)
    if collect_warnings:
        bad_ids = {cid for cid, st in state.items() if st in ("rejected", "retired")}

        # 既存確定分の枠インデックス (W03 用)
        cf_forms_by_key: Dict[str, Dict[str, List[str]]] = {}
        cf_events_by_key: Dict[str, List[str]] = {}
        cf_states_by_key_at: Dict[Tuple[str, int], List[str]] = {}
        cf_minds_by_key: Dict[Tuple[str, str, int], List[str]] = {}
        cf_closes_by_thread: Dict[str, List[str]] = {}
        for cid in confirmed_ids:
            _, c_row = entries_by_id[cid]
            c_kind = c_row.get("kind")
            if c_kind == "fact":
                cf_forms_by_key.setdefault(c_row["key"], {}).setdefault(
                    c_row["form"], []
                ).append(cid)
                if c_row["form"] == "event":
                    cf_events_by_key.setdefault(c_row["key"], []).append(cid)
                else:
                    cf_states_by_key_at.setdefault(
                        (c_row["key"], c_row["at"]), []
                    ).append(cid)
            elif c_kind == "mind":
                cf_minds_by_key.setdefault(
                    (c_row["who"], c_row["fact"], c_row["at"]), []
                ).append(cid)
            elif c_kind == "close":
                cf_closes_by_thread.setdefault(c_row["thread"], []).append(cid)

        pending_ids = sorted(
            [pid for pid, st in state.items() if st == "pending"],
            key=lambda pid: entries_by_id[pid][0],
        )
        for pid in pending_ids:
            p_idx, p_row = entries_by_id[pid]

            # W01: 却下・撤回済み項目への直接・間接の依存
            hit_bad: Set[str] = set()
            visited: Set[str] = set()
            queue: deque[str] = deque(deps_by_id.get(pid, set()))
            while queue:
                cur = queue.popleft()
                if cur in visited:
                    continue
                visited.add(cur)
                if cur in bad_ids:
                    hit_bad.add(cur)
                for nxt in deps_by_id.get(cur, set()):
                    if nxt not in visited:
                        queue.append(nxt)
            if hit_bad:
                issues.append(
                    _make_issue(
                        "warning",
                        "W01",
                        _json_pointer("log", p_idx),
                        [pid] + sorted(hit_bad),
                        f"仮の項目 '{pid}' が却下・撤回済みの項目に依存しています",
                    )
                )

            # W03: 今承認すると既存の確定分と衝突する仮の項目
            conflicts: Set[str] = set()
            p_kind = p_row.get("kind")
            if p_kind == "fact":
                f_key = p_row["key"]
                f_form = p_row["form"]
                existing_forms = cf_forms_by_key.get(f_key, {})
                for other_form, f_ids in existing_forms.items():
                    if other_form != f_form:
                        conflicts.update(f_ids)
                if f_form == "event":
                    conflicts.update(cf_events_by_key.get(f_key, []))
                else:
                    conflicts.update(cf_states_by_key_at.get((f_key, p_row["at"]), []))
            elif p_kind == "mind":
                conflicts.update(
                    cf_minds_by_key.get(
                        (p_row["who"], p_row["fact"], p_row["at"]), []
                    )
                )
            elif p_kind == "close":
                conflicts.update(cf_closes_by_thread.get(p_row["thread"], []))
            if conflicts:
                issues.append(
                    _make_issue(
                        "warning",
                        "W03",
                        _json_pointer("log", p_idx),
                        [pid] + sorted(conflicts),
                        f"仮の項目 '{pid}' を承認すると既存の確定分と同じ枠で衝突します",
                    )
                )

        # W02: 未回収かつ due <= N、または完結点検で未回収（約束ごとに1回）
        for p_idx, pid, p_row in open_promises:
            if is_final:
                issues.append(
                    _make_issue(
                        "warning",
                        "W02",
                        _json_pointer("log", p_idx),
                        [pid],
                        f"完結点検で約束 '{pid}' が未回収です",
                    )
                )
            elif (
                through is not None
                and "due" in p_row
                and p_row["due"] <= through
            ):
                issues.append(
                    _make_issue(
                        "warning",
                        "W02",
                        _json_pointer("log", p_idx),
                        [pid],
                        f"約束 '{pid}' が回収目安 due={p_row['due']} を過ぎても未回収です（位置 {through}）",
                    )
                )

    return issues, counts


def _check_base_relation(
    base_data: Any,
    curr_data: Any,
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not isinstance(base_data, dict) or not isinstance(curr_data, dict):
        return issues

    if base_data.get("schema") != curr_data.get("schema"):
        issues.append(
            _make_issue(
                "error",
                "E08",
                "/schema",
                [],
                "前版と現行版で schema が一致しません",
            )
        )
    if base_data.get("work") != curr_data.get("work"):
        issues.append(
            _make_issue(
                "error",
                "E08",
                "/work",
                [],
                "前版と現行版で work が一致しません",
            )
        )

    base_log = base_data.get("log")
    curr_log = curr_data.get("log")
    if not isinstance(base_log, list) or not isinstance(curr_log, list):
        return issues

    if len(curr_log) < len(base_log):
        issues.append(
            _make_issue(
                "error",
                "E08",
                "/log",
                [],
                "現行版の log が前版より短く、既存行が削除されています",
            )
        )

    for i in range(min(len(base_log), len(curr_log))):
        if not _strict_equal(base_log[i], curr_log[i]):
            ids: List[str] = []
            for entry in (base_log[i], curr_log[i]):
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    if entry["id"]:
                        ids.append(entry["id"])
            issues.append(
                _make_issue(
                    "error",
                    "E08",
                    _json_pointer("log", i),
                    ids,
                    f"前版の log[{i}] と現行版の log[{i}] が一致しません（既存行の変更・並べ替え禁止）",
                )
            )
    return issues


def _parse_through(raw: str) -> int:
    if not re.fullmatch(r"\d+", raw):
        raise ValueError(f"--through は 0 以上 {MAX_INT} 以下の整数を指定してください")
    val = int(raw)
    if not (0 <= val <= MAX_INT):
        raise ValueError(f"--through は 0 以上 {MAX_INT} 以下の整数を指定してください")
    return val


class _QuietArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def _format_human(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    exit_code = result["exit"]
    if exit_code == 0:
        lines.append("結果: 合格（エラーなし）")
    elif exit_code == 1:
        lines.append("結果: 台帳不正（エラーあり）")
    else:
        lines.append("結果: 実行不能")

    if not result["base_checked"]:
        lines.append("前版検査: 未指定（現行ファイル内のみの検査。履歴保全は未保証）")
    else:
        lines.append("前版検査: 実施")

    through_label = "未指定（全件）" if result["through"] is None else str(result["through"])
    lines.append(f"読書位置: {through_label} / 完結点検: {'あり' if result['final'] else 'なし'}")

    counts = result["counts"]
    if counts is not None:
        lines.append(
            "件数（判断行を除く）: "
            f"仮={counts['pending']} / 確定={counts['confirmed']} / "
            f"却下={counts['rejected']} / 撤回={counts['retired']}"
        )
        lines.append(
            "約束（読書範囲内の確定分）: "
            f"未回収={counts['open']} / 回収={counts['paid']} / "
            f"取り下げ={counts['released']}"
        )
    elif exit_code == 1:
        lines.append("件数: エラーがあるため正本の件数は算出していません")

    issues = result["issues"]
    if issues:
        lines.append(f"指摘 ({len(issues)}件):")
        for issue in issues:
            level_jp = "注意" if issue["level"] == "warning" else "エラー"
            path_str = issue["path"] if issue["path"] else "<ファイル全体>"
            id_str = f" [{', '.join(issue['ids'])}]" if issue["ids"] else ""
            lines.append(
                f"  - {level_jp} {issue['code']} {path_str}{id_str}: {issue['message']}"
            )
    else:
        lines.append("指摘: なし")

    return "\n".join(lines)


def _emit(result: Dict[str, Any], as_json: bool) -> int:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human(result))
    return result["exit"]


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in raw_argv

    parser = _QuietArgumentParser(
        prog="validate_ledger.py",
        description="作品台帳 (ledger.json) の読み取り専用バリデータ",
    )
    parser.add_argument("ledger", help="検査対象の ledger.json")
    parser.add_argument("--base", default=None, help="更新前の信頼できる版")
    parser.add_argument("--through", default=None, help="読者へ提示し終えた最後の位置 (0以上の整数)")
    parser.add_argument("--final", action="store_true", help="完結時の点検を行う")
    parser.add_argument("--json", action="store_true", help="機械向け JSON を標準出力へ出す")

    try:
        args = parser.parse_args(raw_argv)
        through: Optional[int] = (
            _parse_through(args.through) if args.through is not None else None
        )
    except ValueError as exc:
        result = {
            "exit": 2,
            "base_checked": False,
            "through": None,
            "final": False,
            "issues": [_make_issue("error", "IO", "", [], f"引数が不正です: {exc}")],
            "counts": None,
        }
        return _emit(result, as_json)

    as_json = bool(args.json)
    is_final = bool(args.final)
    base_checked = args.base is not None

    # 対象ファイルの読み込み
    curr_data, curr_load_issues, curr_io = _load_json_strict(args.ledger, "対象ファイル")
    if curr_io:
        result = {
            "exit": 2,
            "base_checked": base_checked,
            "through": through,
            "final": is_final,
            "issues": _sort_issues(curr_load_issues),
            "counts": None,
        }
        return _emit(result, as_json)

    # 前版ファイルの読み込み（指定時）
    base_data: Optional[Any] = None
    base_load_issues: List[Dict[str, Any]] = []
    if base_checked:
        base_data, base_load_issues, base_io = _load_json_strict(
            args.base, "前版ファイル (--base)"
        )
        if base_io:
            result = {
                "exit": 2,
                "base_checked": True,
                "through": through,
                "final": is_final,
                "issues": _sort_issues(base_load_issues),
                "counts": None,
            }
            return _emit(result, as_json)

    all_issues: List[Dict[str, Any]] = []
    all_issues.extend(curr_load_issues)

    counts: Optional[Dict[str, int]] = None
    if curr_data is not None:
        doc_issues, counts = _validate_document(
            curr_data,
            through=through,
            is_final=is_final,
            collect_warnings=(len(curr_load_issues) == 0),
        )
        all_issues.extend(doc_issues)

    if base_checked:
        base_errors = list(base_load_issues)
        if base_data is not None:
            b_doc_issues, _ = _validate_document(
                base_data, through=None, is_final=False, collect_warnings=False
            )
            base_errors.extend(i for i in b_doc_issues if i["level"] == "error")
        if base_errors:
            all_issues.append(
                _make_issue(
                    "error",
                    "E08",
                    "",
                    [],
                    "前版ファイル (--base) 自体にエラーがあるため履歴を比較できません",
                )
            )
            for err in base_errors:
                all_issues.append(
                    _make_issue(
                        "error",
                        "E08",
                        err["path"],
                        err["ids"],
                        f"前版 (--base): {err['code']} {err['message']}",
                    )
                )
        elif curr_data is not None:
            all_issues.extend(_check_base_relation(base_data, curr_data))

    sorted_issues = _sort_issues(all_issues)
    has_errors = any(i["level"] == "error" for i in sorted_issues)
    exit_code = 1 if has_errors else 0
    if has_errors:
        counts = None

    result = {
        "exit": exit_code,
        "base_checked": base_checked,
        "through": through,
        "final": is_final,
        "issues": sorted_issues,
        "counts": counts,
    }
    return _emit(result, as_json)


if __name__ == "__main__":
    sys.exit(main())
