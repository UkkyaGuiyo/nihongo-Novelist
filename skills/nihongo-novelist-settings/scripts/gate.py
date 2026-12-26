"""企画・章別の承認記録と承認対象の現在の SHA-256 を照合する。"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from settings_core import (Invalid, choices, identifier, load, require, shape,
                           string, table_rows)

STAGES = ("concept", "outline", "scene", "draft", "final")
HASH = re.compile(r"[0-9a-f]{64}\Z")


def key_for(stage, chapter):
    if stage in ("concept", "outline"):
        require(chapter == "", f"{stage}: 章指定は不要")
    else:
        require(identifier(chapter), f"{stage}: 章 ID が必要")
    return stage, chapter


def previous(stage, chapter):
    if stage == "concept":
        return None
    if stage == "outline":
        return "concept", ""
    if stage == "scene":
        return "outline", ""
    return STAGES[STAGES.index(stage) - 1], chapter


def artifact(root, stage, chapter):
    if stage in ("concept", "outline"):
        return root / "workflow" / (stage + ".md")
    return root / "workflow" / chapter / ("scene.md" if stage == "scene" else stage + ".txt")


def digest(root, stage, chapter):
    path = artifact(root, stage, chapter)
    raw = path.read_bytes()
    require(bool(raw.decode("utf-8-sig").strip()), f"承認対象が空: {path}")
    return hashlib.sha256(raw).hexdigest()


def approvals(root, project):
    rows = table_rows(root, "workflow.toml", "approvals")
    by_id, latest = {}, {}
    for row in rows:
        shape(row, {"id": identifier, "stage": choices(*STAGES),
                    "chapter": lambda x: x == "" or identifier(x),
                    "sha256": lambda x: isinstance(x, str) and HASH.fullmatch(x) is not None,
                    "prior": lambda x: x == "" or identifier(x), "evidence": string}, {}, "approval")
        rid = row["id"]
        stage, chapter = key_for(row["stage"], row["chapter"])
        require(not chapter or chapter in project["chapters"], f"{rid}: 未登録の章")
        require(rid not in by_id, f"承認ID重複 {rid}")
        predecessor = previous(stage, chapter)
        expected = latest[predecessor]["id"] if predecessor in latest else ""
        require((predecessor is None and row["prior"] == "") or
                (predecessor is not None and expected and row["prior"] == expected),
                f"{rid}: 先行承認がない、または直前の承認を参照していない")
        by_id[rid] = row
        latest[(stage, chapter)] = row
    return rows, latest


def current(root, latest, stage, chapter):
    row = latest.get((stage, chapter))
    require(row is not None, f"未承認: {stage}/{chapter}")
    parent = previous(stage, chapter)
    if parent:
        prior = current(root, latest, *parent)
        require(row["prior"] == prior["id"], f"先行承認更新により失効: {row['id']}")
    require(row["sha256"] == digest(root, stage, chapter), f"内容変更により失効: {row['id']}")
    return row


def enter(root, latest, stage, chapter):
    prior = previous(stage, chapter)
    return current(root, latest, *prior)["id"] if prior else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("check", "completed", "prepare"):
        p = sub.add_parser(cmd)
        p.add_argument("stage", choices=STAGES)
        p.add_argument("--chapter", default="")
        if cmd == "prepare":
            p.add_argument("--id", required=True)
            p.add_argument("--evidence", required=True)
    sub.add_parser("validate")
    args = parser.parse_args()
    try:
        project = load(args.root)[0]
        rows, latest = approvals(args.root, project)
        if args.command == "validate":
            print("承認台帳の形式: OK（承認の鮮度は completed で個別確認）")
            return 0
        stage, chapter = key_for(args.stage, args.chapter)
        require(not chapter or chapter in project["chapters"], "未登録の章")
        if args.command == "completed":
            row = current(args.root, latest, stage, chapter)
            print(f"承認有効: {row['id']}")
        elif args.command == "check":
            enter(args.root, latest, stage, chapter)
            print(f"着手可: {stage}/{chapter}")
        else:
            require(identifier(args.id) and args.id not in {r["id"] for r in rows}, "ID 不正/重複")
            require(string(args.evidence), "作者の承認証拠が必要")
            row = {"id": args.id, "stage": stage, "chapter": chapter,
                   "sha256": digest(args.root, stage, chapter),
                   "prior": enter(args.root, latest, stage, chapter),
                   "evidence": args.evidence}
            print("# 候補のみ。作者がこのハッシュの成果物を明示承認した場合に限り追記。")
            print("[[approvals]]")
            for k, v in row.items():
                print(f"{k} = {json.dumps(v, ensure_ascii=False)}")
        return 0
    except (Invalid, OSError, UnicodeError) as exc:
        print(f"ゲート停止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
