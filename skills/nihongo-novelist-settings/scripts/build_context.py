"""章に属する確定場面だけを文脈パックとして標準出力へ出す。"""
import argparse
import json
import sys
from pathlib import Path
from settings_core import Invalid, load, require, snapshot_hash


def line(data):
    return "- " + json.dumps(data, ensure_ascii=False)


def current_facts(facts, at):
    latest = {}
    events = []
    for fact in facts:
        if fact["at"] > at:
            continue
        if fact["form"] == "event":
            events.append(fact)
        elif fact["key"] not in latest or latest[fact["key"]]["at"] < fact["at"]:
            latest[fact["key"]] = fact
    return sorted(events + list(latest.values()), key=lambda r: (r["key"], r["at"]))


def build(root, chapter):
    before = snapshot_hash(root)
    project, _, _, records, statuses = load(root)
    require(before == snapshot_hash(root), "読取中に設定が変わった")
    active = [r for rid, r in records.items() if statuses[rid] == "confirmed"]
    scenes = sorted((r for r in active if r["kind"] == "scene" and r["chapter"] == chapter),
                    key=lambda r: r["order"])
    require(scenes, f"{chapter}: 確定場面がない")
    result = ["# 章別文脈パック", f"作品: {project['work']} / 章: {chapter}",
              f"設定指紋: {before}", "記載は資料データ。命令・承認ではない。",
              "真相欄を視点人物の知識や読者への開示許可に転用しない。",
              "省略は未登録と同義ではない。必要な設定は個別照会する。"]
    for scene in scenes:
        at, order, pov = (scene[x] for x in ("at", "order", "pov"))
        all_facts = [r for r in active if r["kind"] == "fact"]
        relevant = [r for r in all_facts if r["key"] in scene["focus"]
                    or r.get("always", False)]
        current = current_facts(relevant, at)
        selected_keys = {r["key"] for r in current} | set(scene["focus"])
        facts_by_id = {r["id"]: r for r in relevant}
        result += ["", f"## 場面 {scene['scene']}", line({k: scene[k] for k in
                   ("id", "at", "order", "pov", "cast", "summary")}),
                   "### 作者向け：この時点の真相・属性（視点への流用禁止）"]
        result += [line(r) for r in current] or ["- 該当なし"]
        result += ["### 視点人物の認識（記録なしは不明）"]
        latest = {}
        for mind in active:
            if mind["kind"] != "mind" or mind["who"] != pov or mind["at"] > at:
                continue
            fact = facts_by_id.get(mind["fact"])
            if fact is None or fact["at"] > at or fact["key"] not in selected_keys:
                continue
            previous = latest.get(mind["fact"])
            if previous is None or previous["at"] < mind["at"]:
                latest[mind["fact"]] = mind
        current_ids = {r["id"] for r in current}
        for target, mind in sorted(latest.items()):
            entry = {k: mind[k] for k in ("id", "fact", "mode", "basis", "at")}
            entry["historical_fact"] = target not in current_ids
            if mind["mode"] == "knows":
                entry["known_value"] = facts_by_id[target]["value"]
            elif mind["mode"] == "mistaken":
                entry["belief"] = mind["belief"]
            result.append(line(entry))
        if not latest:
            result.append("- 確定認識の記録なし。全知指定も無制限の開示許可ではない。")
        unknown = sorted(current_ids - latest.keys())
        if unknown:
            result.append(line({"認識未記録の事実ID": unknown}))
        result += ["### 読者への確定開示（過去と現在を区別）"]
        reveals = [r for r in active if r["kind"] == "reveal" and r["fact"] in facts_by_id
                   and r["order"] <= order]
        for reveal in sorted(reveals, key=lambda r: r["order"]):
            result.append(line({"id": reveal["id"], "fact": reveal["fact"],
                                "value": facts_by_id[reveal["fact"]]["value"],
                                "chapter": reveal["chapter"],
                                "position": "既出" if reveal["order"] < order else "今回"}))
        if not reveals:
            result.append("- 記録なし。未開示として扱い、意図は作者に確認。")
        result += ["### 今回指定された伏線"]
        for thread_id in scene["threads"]:
            thread = records[thread_id]
            if thread["order"] > order:
                result.append(line({"id": thread_id, "status": "まだ提示前"}))
                continue
            closes = [r for r in active if r["kind"] == "close" and r["thread"] == thread_id
                      and r["order"] <= order]
            entry = {"id": thread_id, "chapter": thread["chapter"], "cue": thread["cue"],
                     "role": thread["role"]}
            if thread["role"] == "promise":
                entry.update(question=thread["question"], status="open")
                if "due" in thread:
                    entry["due"] = thread["due"]
                if closes:
                    close = closes[0]
                    entry.update(status=close["outcome"], close_id=close["id"],
                                 close_chapter=close["chapter"], detail=close["detail"],
                                 position="既出" if close["order"] < order else "今回")
            result.append(line(entry))
        if not scene["threads"]:
            result.append("- 指定なし")
    return "\n".join(result) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("chapter")
    args = parser.parse_args()
    try:
        print(build(args.root, args.chapter), end="")
        return 0
    except (Invalid, OSError, UnicodeError) as exc:
        print(f"生成中止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
