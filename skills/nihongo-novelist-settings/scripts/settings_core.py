"""TOML 正本の型・参照・承認履歴を検証する。Python 3.11+."""
import hashlib
import json
import re
import tomllib
from pathlib import Path

DOMAINS = {
    "world": {"fact"},
    "characters": {"fact", "mind"},
    "plot": {"scene", "reveal"},
    "threads": {"thread", "close"},
}
ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}\Z")
NUMBER_MAX = 9_007_199_254_740_991


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def read_toml(path):
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise Invalid(f"{path}: {exc}") from exc


def string(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def identifier(value):
    return string(value) and ID.fullmatch(value) is not None


def key(value):
    return string(value) and KEY.fullmatch(value) is not None


def number(value):
    return type(value) is int and 0 <= value <= NUMBER_MAX


def positive(value):
    return number(value) and value > 0


def choices(*options):
    return lambda value: isinstance(value, str) and value in options


def unique_list(value, predicate):
    return isinstance(value, list) and all(predicate(x) for x in value) and len(set(value)) == len(value)


def ids(value):
    return unique_list(value, identifier)


def strings(value):
    return unique_list(value, string)


def keys(value):
    return unique_list(value, key)


def shape(row, required, optional, where):
    require(isinstance(row, dict), f"{where}: 表が必要")
    missing = set(required) - row.keys()
    unknown = row.keys() - set(required) - set(optional)
    require(not missing and not unknown, f"{where}: 不足={sorted(missing)} 不明={sorted(unknown)}")
    for field, validator in (required | optional).items():
        if field in row:
            require(validator(row[field]), f"{where}.{field}: 値または型が不正")


def table_rows(root, filename, field):
    data = read_toml(root / filename)
    shape(data, {field: lambda x: isinstance(x, list)}, {}, filename)
    return data[field]


COMMON = {"id": identifier, "seq": positive, "kind": string, "source": string}
FIELDS = {
    "fact": ({"form": choices("event", "state"), "key": key, "at": number, "value": string},
             {"owner": identifier, "always": lambda x: type(x) is bool}),
    "mind": ({"who": identifier, "fact": identifier, "at": number,
              "mode": choices("knows", "mistaken", "unaware"), "basis": string}, {"belief": string}),
    "scene": ({"chapter": identifier, "scene": identifier, "at": number, "order": number,
               "pov": identifier, "cast": ids, "focus": keys, "threads": ids, "summary": string}, {}),
    "reveal": ({"fact": identifier, "order": number, "chapter": identifier}, {}),
    "thread": ({"role": choices("promise", "texture"), "order": number, "chapter": identifier, "cue": string},
               {"question": string, "due": number}),
    "close": ({"thread": identifier, "outcome": choices("paid", "released"), "order": number,
               "chapter": identifier, "detail": string}, {}),
}
DECISION = {"id": identifier, "seq": positive, "evidence": string, "confirm": ids, "reject": ids, "retire": ids}
VOICE = {"owner": identifier, "style": string, "never": strings, "habit": strings,
         "pressure": string, "goal": string}


def validate_voices(root, persons):
    # 声カード（voices.toml）は任意。承認履歴の対象ではなく、型と参照だけを検証する。
    path = root / "voices.toml"
    if not path.exists():
        return
    data = read_toml(path)
    shape(data, {"voices": lambda x: isinstance(x, list)}, {}, "voices.toml")
    owners = set()
    for row in data["voices"]:
        shape(row, VOICE, {}, "voices.toml")
        require(row["owner"] not in owners, f"voices.toml: 声カードが重複 {row['owner']}")
        owners.add(row["owner"])
        require(row["owner"] in persons, f"voices.toml: 未知の人物 {row['owner']}")


def dependencies(row):
    result = set(row.get("needs", []))
    if row["kind"] in ("mind", "reveal"):
        result.add(row["fact"])
    if row["kind"] == "close":
        result.add(row["thread"])
    return result


def validate_record(row, domain, earlier):
    require(isinstance(row, dict), f"{domain}: records 要素は表")
    kind = row.get("kind")
    require(isinstance(kind, str) and kind in DOMAINS[domain], f"{domain}: kind 不正")
    required, optional = FIELDS[kind]
    shape(row, COMMON | required, {"needs": ids} | optional, row.get("id", domain))
    rid = row["id"]
    require(dependencies(row) <= earlier.keys(), f"{rid}: 依存先は先行登録済み項目のみ")
    if kind == "fact":
        require(("owner" in row) == (domain == "characters"), f"{rid}: owner は人物事実だけ必須")
        require("always" not in row or domain == "world", f"{rid}: always は世界事実だけ")
    if kind in ("mind", "reveal"):
        fact = earlier[row["fact"]]
        require(fact["kind"] == "fact", f"{rid}: 参照先は fact")
        if kind == "mind":
            require(row["at"] >= fact["at"], f"{rid}: 認識が事実より前")
            require(("belief" in row) == (row["mode"] == "mistaken"), f"{rid}: belief 条件不正")
            require(row.get("belief") != fact["value"], f"{rid}: 誤認と事実が同一")
    if kind == "scene":
        require(row["pov"] == "omniscient" or row["pov"] in row["cast"], f"{rid}: 視点人物が cast にない")
        for target in row["threads"]:
            require(target in earlier and earlier[target]["kind"] == "thread", f"{rid}: 不明な伏線 {target}")
    if kind == "thread":
        promise = row["role"] == "promise"
        require(("question" in row) == promise, f"{rid}: question 条件不正")
        require("due" not in row or (promise and row["due"] >= row["order"]), f"{rid}: due 条件不正")
    if kind == "close":
        thread = earlier[row["thread"]]
        require(thread["kind"] == "thread" and thread["role"] == "promise", f"{rid}: 回収先は promise")
        require(row["order"] >= thread["order"], f"{rid}: 回収が提示より前")


def confirmed_invariants(records, status):
    active = {rid: r for rid, r in records.items() if status[rid] == "confirmed"}
    seen = {}
    fact_types = {}
    for rid, row in active.items():
        kind = row["kind"]
        require(dependencies(row) <= active.keys(), f"{rid}: 未確定または撤回済みの依存先")
        if kind == "fact":
            identity = (row["form"], row.get("owner"))
            require(fact_types.setdefault(row["key"], identity) == identity, f"{rid}: 同じ key の型/owner が異なる")
            slot = (kind, row["key"], row["at"] if row["form"] == "state" else None)
        elif kind == "mind":
            slot = (kind, row["who"], row["fact"], row["at"])
        elif kind == "scene":
            slot = (kind, row["chapter"], row["scene"])
            order_slot = ("scene-order", row["order"])
            require(order_slot not in seen, f"{rid}: 場面の提示順が重複")
            seen[order_slot] = rid
            # focus は検索キー。まだ成立しないキーを埋筆根拠にしない。
            for focus in row["focus"]:
                require(any(f["kind"] == "fact" and f["key"] == focus and f["at"] <= row["at"]
                            for f in active.values()), f"{rid}: focus 未確定/未来 {focus}")
            for thread in row["threads"]:
                require(thread in active, f"{rid}: 未確定の伏線参照 {thread}")
        elif kind == "close":
            slot = (kind, row["thread"])
        elif kind == "reveal":
            slot = (kind, row["fact"], row["order"])
        else:
            continue
        require(slot not in seen, f"{rid}: {seen.get(slot)} と確定項目が競合")
        seen[slot] = rid


def load(root):
    root = Path(root)
    project = read_toml(root / "project.toml")
    shape(project, {"schema": lambda x: type(x) is int and x == 1, "work": identifier,
                    "title": string, "indent": choices("all", "narration", "off"),
                    "forbidden": lambda v: strings(v) and all("\n" not in x and "\r" not in x for x in v), "chapters": ids}, {}, "project.toml")
    groups = {domain: table_rows(root, domain + ".toml", "records") for domain in DOMAINS}
    decisions = table_rows(root, "decisions.toml", "decisions")
    sequence = []
    for domain, rows in groups.items():
        for row in rows:
            require(isinstance(row, dict) and positive(row.get("seq")), f"{domain}: seq 不正")
            sequence.append((row["seq"], domain, row))
        require([r["seq"] for r in rows] == sorted(r["seq"] for r in rows), f"{domain}: seq 順が逆")
    for d in decisions:
        shape(d, DECISION, {}, "decision")
        sequence.append((d["seq"], "decision", d))
    require([d["seq"] for d in decisions] == sorted(d["seq"] for d in decisions), "decision: seq 順が逆")
    require(len({s for s, _, _ in sequence}) == len(sequence), "seq 重複")
    records, status, used = {}, {}, set()
    for _, domain, row in sorted(sequence, key=lambda t: t[0]):
        rid = row.get("id")
        require(identifier(rid) and rid not in used, f"ID 不正または重複: {rid!r}")
        used.add(rid)
        if domain != "decision":
            validate_record(row, domain, records)
            if "chapter" in row:
                require(row["chapter"] in project["chapters"], f"{rid}: 未登録の章")
            records[rid] = row
            status[rid] = "proposed"
            continue
        confirm, reject, retire = (set(row[k]) for k in ("confirm", "reject", "retire"))
        require(confirm or reject or retire, f"{rid}: 空の判断")
        require(not (confirm & reject or confirm & retire or reject & retire), f"{rid}: 判断対象の重複")
        for targets, old, new in ((confirm, "proposed", "confirmed"),
                                  (reject, "proposed", "rejected"),
                                  (retire, "confirmed", "retired")):
            for target in targets:
                require(status.get(target) == old, f"{rid}: {target} は {old} ではない")
                status[target] = new
        confirmed_invariants(records, status)
    persons = {row["owner"] for row in records.values() if row["kind"] == "fact" and "owner" in row}
    persons |= {row["who"] for row in records.values() if row["kind"] == "mind"}
    validate_voices(root, persons)
    return project, groups, decisions, records, status


def check_append(old, new):
    require(old[0]["work"] == new[0]["work"], "作品 ID が変更された")
    max_seq = max([0] + [r["seq"] for r in old[3].values()] + [d["seq"] for d in old[2]])
    for before, after in [(old[1][k], new[1][k]) for k in DOMAINS] + [(old[2], new[2])]:
        require(after[:len(before)] == before, "過去行が変更または削除された")
        require(all(r["seq"] > max_seq for r in after[len(before):]), "追記 seq が過去に割り込んだ")


def snapshot_hash(root):
    # 生成物の鮮度確認用。設定内容を承認済みとみなす値ではない。
    digest = hashlib.sha256()
    for name in ("project", *DOMAINS, "decisions"):
        path = root / (name + ".toml")
        digest.update(name.encode("ascii") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def dump_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))
