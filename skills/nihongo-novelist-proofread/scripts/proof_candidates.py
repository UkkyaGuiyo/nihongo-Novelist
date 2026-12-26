"""候補の位置だけを列挙する。誤りの確定や本文編集は行わない。"""
import argparse
import json
import sys
import tomllib
from pathlib import Path

OPEN = {"「": "」", "『": "』", "（": "）", "【": "】", "〈": "〉", "《": "》"}
CLOSE = set(OPEN.values())


def scan(text, groups):
    stack, candidates = [], []
    occurrences = {group: {word: [] for word in words} for group, words in groups.items()}
    for number, line in enumerate(text.splitlines(), 1):
        for column, char in enumerate(line, 1):
            if char in OPEN:
                stack.append((char, number, column))
            elif char in CLOSE:
                if stack and OPEN[stack[-1][0]] == char:
                    stack.pop()
                else:
                    candidates.append({"type": "bracket_candidate", "line": number, "column": column,
                                       "text": char, "reason": "対応する開き括弧を確認できない"})
        for group, words in groups.items():
            for word in words:
                begin = 0
                while (index := line.find(word, begin)) >= 0:
                    occurrences[group][word].append({"line": number, "column": index + 1})
                    begin = index + 1
    for char, number, column in stack:
        candidates.append({"type": "bracket_candidate", "line": number, "column": column,
                           "text": char, "reason": "対応する閉じ括弧を確認できない"})
    variants = [{"group": group, "forms": {word: loc for word, loc in forms.items() if loc}}
                for group, forms in occurrences.items() if sum(bool(loc) for loc in forms.values()) > 1]
    return {"bracket_candidates": sorted(candidates, key=lambda x: (x["line"], x["column"])),
            "variant_groups": variants,
            "warning": "括弧や表記候補は誤りではない。引用、話者、時代、意図を原文で確認する。"}


def load_groups(path):
    if path is None:
        return {}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if set(data) != {"variants"} or not isinstance(data["variants"], dict):
        raise ValueError("variants 表が必要")
    for name, words in data["variants"].items():
        if (not isinstance(words, list) or len(words) < 2
                or not all(isinstance(w, str) and w.strip() and "\n" not in w for w in words)
                or len(set(words)) != len(words)):
            raise ValueError(f"表記グループ不正: {name}")
    return data["variants"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--variants", type=Path)
    args = p.parse_args()
    try:
        text = args.file.read_text(encoding="utf-8-sig")
        print(json.dumps(scan(text, load_groups(args.variants)), ensure_ascii=False, indent=2))
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"検査中止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
