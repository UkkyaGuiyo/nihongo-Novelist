import argparse
import sys
from pathlib import Path
from gate import approvals
from settings_core import Invalid, check_append, dependencies, dump_json, load


def main():
    parser = argparse.ArgumentParser(description="設定と承認履歴の検証")
    parser.add_argument("root", type=Path)
    parser.add_argument("--against", type=Path, help="更新前の独立コピー")
    parser.add_argument("--history", help="事実keyの履歴（全状態）")
    parser.add_argument("--threads-at", type=int, help="指定提示順における確定伏線一覧")
    args = parser.parse_args()
    try:
        data = load(args.root)
        current_approvals, _ = approvals(args.root, data[0])
        if args.against:
            old = load(args.against)
            check_append(old, data)
            old_approvals, _ = approvals(args.against, old[0])
            if current_approvals[:len(old_approvals)] != old_approvals:
                raise Invalid("過去のゲート承認が変更または削除された")
        status = data[4]
        records = data[3]
        if args.threads_at is not None and args.threads_at < 0:
            raise Invalid("提示順は非負整数")
        active = [r for rid, r in records.items() if status[rid] == "confirmed"]
        threads = []
        if args.threads_at is not None:
            for row in active:
                if row["kind"] != "thread" or row["order"] > args.threads_at:
                    continue
                close = next((c for c in active if c["kind"] == "close" and
                              c["thread"] == row["id"] and c["order"] <= args.threads_at), None)
                threads.append({"thread": row, "state": close["outcome"] if close else
                                "open" if row["role"] == "promise" else "texture", "close": close})
        history = [{"record": r, "status": status[r["id"]]} for r in records.values()
                   if r["kind"] == "fact" and r["key"] == args.history]
        dump_json({"history": history if args.history is not None else None,
                   "threads": threads if args.threads_at is not None else None, "ok": True, "work": data[0]["work"], "states": status,
                   "proposed_with_inactive_dependencies": [
                       rid for rid, row in data[3].items()
                       if status[rid] == "proposed" and any(
                           status.get(dep) in ("rejected", "retired") for dep in
                           dependencies(row)
                       )
                   ]})
        return 0
    except (Invalid, OSError, UnicodeError) as exc:
        print(f"検証失敗: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
