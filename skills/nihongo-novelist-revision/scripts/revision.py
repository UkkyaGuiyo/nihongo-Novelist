"""原稿比較、改稿観測の集計、明示採用済み助言の抽出。全操作読取専用。"""
import argparse
import difflib
import hashlib
import json
import re
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
HASH = re.compile(r"[a-f0-9]{64}\Z")
REGISTERS = {"narration", "dialogue", "mixed"}
CATEGORIES = {"compression", "expansion", "dialogue_balance", "ending", "rhythm",
              "word_choice", "viewpoint", "other"}
COUNTS = ("support", "counter", "unchanged", "uncertain")
SCOPE = ("work", "narrator", "register", "pattern")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def ident(value):
    return nonempty(value) and ID.fullmatch(value) is not None


def validate_fields(row, required, optional=()):
    require(isinstance(row, dict), "表が必要")
    require(set(required) <= row.keys() <= set(required) | set(optional), "必須欄不足または未知の欄")


def scope(row):
    return tuple(row[k] for k in SCOPE)


def stats(text):
    length = dialogue = depth = 0
    for c in text:
        if c == "「":
            depth += 1
        elif c == "」":
            depth -= 1
            if depth < 0:
                # 比率は不明にする。誤植と断定しない。
                return {"nonspace_chars": sum(not x.isspace() for x in text),
                        "dialogue_ratio": None, "quote_balanced": False}
        elif not c.isspace():
            length += 1
            dialogue += depth > 0
    return {"nonspace_chars": sum(not x.isspace() for x in text),
            "dialogue_ratio": round(dialogue / length, 4) if length and depth == 0 else None,
            "quote_balanced": depth == 0}


def compare(before, after):
    a_raw, b_raw = before.read_bytes(), after.read_bytes()
    a = a_raw.decode("utf-8-sig")
    b = b_raw.decode("utf-8-sig")
    left, right = a.splitlines(), b.splitlines()
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    blocks, removed, inserted = [], Counter(), Counter()
    for tag, i, j, k, l in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed.update(x for x in left[i:j] if x.strip())
        inserted.update(x for x in right[k:l] if x.strip())
        blocks.append({"operation": tag, "before_start": i + 1, "before_count": j - i,
                       "after_start": k + 1, "after_count": l - k,
                       "before": left[i:j], "after": right[k:l]})
    # 一致する移動候補。移動か削除＋再追加かは人間が判断する。
    moves = sorted((removed & inserted).items())
    return {"before_sha256": hashlib.sha256(a_raw).hexdigest(),
            "after_sha256": hashlib.sha256(b_raw).hexdigest(),
            "before_metrics": stats(a), "after_metrics": stats(b),
            "same_line_move_candidates": [{"line": x, "count": c} for x, c in moves],
            "blocks": blocks,
            "note": "行単位の差分。分割・結合・移動・改稿理由は未確定。原稿を変更しない。"}


def read_history(path):
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    validate_fields(data, ("schema", "observations", "decisions"))
    require(type(data["schema"]) is int and data["schema"] == 1, "schema 不正")
    require(isinstance(data["observations"], list) and isinstance(data["decisions"], list), "配列が必要")
    by_id, latest, descriptions = {}, {}, {}
    for row in data["observations"]:
        validate_fields(row, ("id", *SCOPE, "scene", "category", "hypothesis",
                              "before_sha256", "after_sha256", "source", "evidence", *COUNTS), ("replaces",))
        for name in ("id", "work", "narrator", "pattern", "scene"):
            require(ident(row[name]), f"{name}: ID 不正")
        rid = row["id"]
        require(rid not in by_id, f"{rid}: ID 重複")
        require(isinstance(row["register"], str) and row["register"] in REGISTERS, f"{rid}: register 不正")
        require(isinstance(row["category"], str) and row["category"] in CATEGORIES, f"{rid}: category 不正")
        require(all(nonempty(row[k]) for k in ("hypothesis", "source", "evidence")), f"{rid}: 説明/出典不足")
        require(all(isinstance(row[k], str) and HASH.fullmatch(row[k])
                    for k in ("before_sha256", "after_sha256")), f"{rid}: ハッシュ不正")
        require(all(type(row[k]) is int and row[k] >= 0 for k in COUNTS), f"{rid}: 計数不正")
        require(sum(row[k] for k in COUNTS) > 0, f"{rid}: 観測なし")
        group = scope(row)
        desc = (row["category"], row["hypothesis"])
        require(descriptions.setdefault(group, desc) == desc, f"{rid}: 同一傾向IDの定義変更")
        slot = (*group, row["scene"])
        prior = latest.get(slot)
        require(row.get("replaces") == (prior["id"] if prior else None)
                and ("replaces" not in row or prior is not None),
                f"{rid}: 同一場面の新記録には直前IDを replaces に指定")
        latest[slot] = by_id[rid] = row
    adopted = {}
    used = set(by_id)
    for row in data["decisions"]:
        validate_fields(row, ("id", *SCOPE, "action", "evidence", "basis"), ("rule",))
        require(all(ident(row[k]) for k in ("id", "work", "narrator", "pattern")), "decision: ID 不正")
        rid = row["id"]
        group = scope(row)
        require(isinstance(row["register"], str) and row["register"] in REGISTERS,
                f"{rid}: register 不正")
        require(rid not in used and group in descriptions, f"{rid}: 重複ID/不明な傾向")
        used.add(rid)
        require(isinstance(row["action"], str) and row["action"] in ("adopt", "withdraw") and nonempty(row["evidence"]),
                f"{rid}: 作者判断の形式不正")
        basis = row["basis"]
        require(isinstance(basis, list) and all(ident(x) for x in basis)
                and len(set(basis)) == len(basis), f"{rid}: basis 不正")
        require(all(x in by_id and scope(by_id[x]) == group for x in basis), f"{rid}: basis の参照不正")
        if row["action"] == "adopt":
            require(basis and any(by_id[x]["support"] > 0 for x in basis)
                    and nonempty(row.get("rule")), f"{rid}: 採用根拠/助言不足")
            adopted[group] = row
        else:
            require(group in adopted and "rule" not in row and basis == [], f"{rid}: 撤回対象不正")
            del adopted[group]
    return list(latest.values()), adopted


def aggregate(observations, adopted):
    groups = defaultdict(list)
    for row in observations:
        groups[scope(row)].append(row)
    reports = []
    for group, rows in groups.items():
        counts = {k: sum(row[k] for row in rows) for k in COUNTS}
        total = counts["support"] + counts["counter"] + counts["unchanged"]
        rate = counts["support"] / total if total else None
        support_scenes = sum(row["support"] > 0 for row in rows)
        counter_scenes = sum(row["counter"] > 0 for row in rows)
        # 優先度は検討順。採用とは完全に独立。
        priority = ("high" if support_scenes >= 3 and rate is not None and rate >= 2/3
                    and counter_scenes <= 1 else "medium" if support_scenes >= 2 else "low")
        reports.append(dict(zip(SCOPE, group)) | {"category": rows[0]["category"],
                       "hypothesis": rows[0]["hypothesis"], "scene_count": len(rows),
                       "support_scenes": support_scenes, "counter_scenes": counter_scenes,
                       "counts": counts, "observed_support_rate": round(rate, 3) if rate is not None else None,
                       "priority": priority, "adopted": group in adopted,
                       "evidence": [{"id": row["id"], "scene": row["scene"],
                                     "reference": row["evidence"], "counts": {k: row[k] for k in COUNTS}}
                                    for row in rows]})
    rank = {"high": 0, "medium": 1, "low": 2}
    return sorted(reports, key=lambda r: (rank[r["priority"]], -r["support_scenes"], scope(r)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("compare")
    pair.add_argument("before", type=Path)
    pair.add_argument("after", type=Path)
    report = sub.add_parser("report")
    report.add_argument("history", type=Path)
    adopted_cmd = sub.add_parser("adopted")
    adopted_cmd.add_argument("history", type=Path)
    for field in ("work", "narrator", "register"):
        adopted_cmd.add_argument("--" + field, required=True)
    args = parser.parse_args()
    try:
        if args.command == "compare":
            output = compare(args.before, args.after)
        else:
            observations, adopted = read_history(args.history)
            if args.command == "report":
                output = {"patterns": aggregate(observations, adopted)}
            else:
                require(ident(args.work) and ident(args.narrator) and args.register in REGISTERS, "scope 不正")
                output = {"adopted": [{"id": row["id"], "pattern": row["pattern"], "rule": row["rule"],
                                      "evidence": row["evidence"]}
                                     for group, row in sorted(adopted.items())
                                     if group[:3] == (args.work, args.narrator, args.register)]}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"処理中止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
