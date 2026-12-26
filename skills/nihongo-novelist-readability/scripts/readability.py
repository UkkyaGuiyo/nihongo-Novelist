"""日本語プレーンテキストの記述統計。品質判定や修正文生成は行わない。"""
import argparse
import json
import re
import statistics
import sys
import unicodedata
from bisect import bisect_right
from collections import Counter
from pathlib import Path

TERMINAL = re.compile(r'[。！？!?]+[」』）】〉》]*')
ENDING = ("でした", "ました", "ません", "だった", "である", "です", "ます",
          "だろう", "ない", "たい", "だ", "た", "る", "う", "い")
# 語として断定せず、漢字列・カタカナ列を候補として使う。
RUN = re.compile(r"[一-龯々〆]+|[ァ-ヺー]+")
STRIP_TAIL = "。！？!?」』）】〉》…‥ \t　"


def sentences(text):
    offset = 0
    for line_no, raw in enumerate(text.splitlines(keepends=True), 1):
        line = raw.rstrip("\r\n")
        cursor = 0
        ends = [match.end() for match in TERMINAL.finditer(line)] + [len(line)]
        for end in ends:
            segment = line[cursor:end]
            trimmed = segment.strip()
            if trimmed:
                left = len(segment) - len(segment.lstrip())
                yield {"text": trimmed, "line": line_no, "column": cursor + left + 1,
                       "offset": offset + cursor + left}
            cursor = end
        offset += len(raw)


def ending(text):
    last = text.rstrip(STRIP_TAIL)
    for suffix in ENDING:
        if last.endswith(suffix):
            return suffix
    return "その他/不明"


def count_nonspace(text):
    return sum(not char.isspace() for char in text)


def character_kind(char):
    name = unicodedata.name(char, "")
    if name.startswith(("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")) or char in "々〆":
        return "kanji"
    if "HIRAGANA LETTER" in name or char == "ゝ" or char == "ゞ":
        return "hiragana"
    if "KATAKANA LETTER" in name or char in "ーゝゞヽヾ":
        return "katakana"
    return "other"


def repeated(text, window, terms):
    # 自動候補は2〜12文字の同一文字種連続列（語彙分割ではない）。
    hits = {(m.start(), m.group()) for m in RUN.finditer(text) if 2 <= len(m.group()) <= 12}
    for term in terms:
        start = 0
        while (pos := text.find(term, start)) >= 0:
            hits.add((pos, term))
            start = pos + 1
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    def location(pos):
        index = bisect_right(line_starts, pos) - 1
        return {"line": index + 1, "column": pos - line_starts[index] + 1}
    last = {}
    results = []
    for pos, term in sorted(hits):
        previous = last.get(term)
        if previous is not None and len(term) <= pos - previous <= window:
            results.append({"candidate": term, "first": location(previous),
                            "second": location(pos), "distance": pos - previous,
                            "method": "指定文字列" if term in terms else "文字種の連続列"})
        last[term] = pos
    return results


def analyze(text, threshold=70, window=80, terms=(), limit=30):
    units = list(sentences(text))
    lengths = [count_nonspace(row["text"]) for row in units]
    n = count_nonspace(text)
    kinds = Counter(character_kind(c) for c in text if not c.isspace())
    endings = [ending(row["text"]) for row in units]
    runs, i = [], 0
    while i < len(endings):
        j = i + 1
        while j < len(endings) and endings[j] == endings[i]:
            j += 1
        if j - i >= 3 and endings[i] != "その他/不明":
            runs.append({"ending_surface": endings[i], "count": j - i,
                         "start": {k: units[i][k] for k in ("line", "column")},
                         "end": {k: units[j-1][k] for k in ("line", "column")}})
        i = j
    long = [{"line": u["line"], "column": u["column"],
             "length": length, "excerpt": u["text"][:80]}
            for u, length in zip(units, lengths) if length >= threshold]
    repeat = repeated(text, window, terms)
    commas = text.count("、") + text.count("，")
    return {"nonspace_chars": n, "sentence_count_approx": len(units),
            "mean_sentence_chars": round(statistics.mean(lengths), 2) if lengths else None,
            "sd_population": round(statistics.pstdev(lengths), 2) if lengths else None,
            "min_sentence_chars": min(lengths) if lengths else None,
            "max_sentence_chars": max(lengths) if lengths else None,
            "char_ratios_percent": {k: round(kinds[k] * 100 / n, 2) if n else None
                                    for k in ("kanji", "hiragana", "katakana", "other")},
            "comma_count": commas, "commas_per_100_chars": round(commas * 100 / n, 2) if n else None,
            "ending_surfaces": dict(Counter(endings)), "long_threshold": threshold,
            "long_count": len(long), "long_examples": long[:limit],
            "ending_run_count": len(runs), "ending_runs": runs[:limit],
            "repeat_window": window, "repeat_count": len(repeat), "repeat_examples": repeat[:limit],
            "max_examples_per_type": limit,
            "note": "文境界・語尾・反復は近似。値の大小を作品の良否や誤りとしない。"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--long", type=int, default=70, help="長文の観察目安")
    p.add_argument("--window", type=int, default=80)
    p.add_argument("--term", action="append", default=[], help="反復を調べる文字列")
    p.add_argument("--limit", type=int, default=30)
    args = p.parse_args()
    if min(args.long, args.window, args.limit) < 1 or any(not t.strip() or "\n" in t for t in args.term):
        p.error("目安は正整数。指定文字列は空・改行不可")
    try:
        text = args.file.read_text(encoding="utf-8-sig")
        print(json.dumps(analyze(text, args.long, args.window, args.term, args.limit),
                         ensure_ascii=False, indent=2))
        return 0
    except (OSError, UnicodeError) as exc:
        print(f"計測中止: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
