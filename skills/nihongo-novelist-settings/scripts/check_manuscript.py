"""一非空行=一段落の UTF-8 プレーンテキストを読み取り専用で検査する。"""
import argparse
import sys
from pathlib import Path
from settings_core import Invalid, dump_json, load


def check(text, project):
    findings = []
    if not text.strip():
        findings.append({"code": "empty", "line": 1, "column": 1, "message": "本文なし"})
        return findings
    for number, paragraph in enumerate(text.splitlines(), 1):
        if not paragraph.strip():
            continue
        starts_dialogue = paragraph.lstrip().startswith(("「", "『"))
        mode = project["indent"]
        if (mode == "all" or (mode == "narration" and not starts_dialogue)) and not paragraph.startswith("　"):
            findings.append({"code": "indent", "line": number, "column": 1,
                             "message": "段落先頭の全角空白なし"})
        for term in project["forbidden"]:
            start = 0
            while (offset := paragraph.find(term, start)) != -1:
                findings.append({"code": "forbidden", "line": number, "column": offset + 1,
                                 "term": term, "message": "指定語の文字列一致"})
                start = offset + 1
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("manuscript", type=Path)
    args = parser.parse_args()
    try:
        project = load(args.root)[0]
        text = args.manuscript.read_text(encoding="utf-8-sig")
        findings = check(text, project)
        dump_json({"findings": findings, "count": len(findings)})
        return 1 if findings else 0
    except (Invalid, OSError, UnicodeError) as exc:
        print(f"検査中止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
