"""標準ライブラリのみの CLI 結合テスト。配布見本は変更しない。"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SKILLS = BASE / "skills"
EX = BASE / "examples"


def run(skill, script, *args):
    return subprocess.run([sys.executable, str(SKILLS / ("nihongo-novelist-" + skill)
                                               / "scripts" / script), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8")


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "work"
        shutil.copytree(EX / "after-hours", self.root)
        self.history = Path(self.tmp.name) / "revision-history.toml"
        shutil.copyfile(EX / "revision-history.toml", self.history)

    def validate(self, *args):
        return run("settings", "validate_settings.py", self.root, *args)

    def patch(self, name, replacement):
        path = self.root / name
        path.write_text(replacement, encoding="utf-8")

    def append(self, name, text):
        path = self.root / name
        with path.open("a", encoding="utf-8") as out:
            out.write(text)

    def gate(self, *args):
        return run("settings", "gate.py", self.root, *args)

    def approve(self, stage, rid, chapter=None):
        args = ["--chapter", chapter] if chapter else []
        result = self.gate("prepare", stage, "--id", rid, "--evidence", "架空作者の試験承認", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.root / "workflow.toml"
        if path.read_text(encoding="utf-8").strip() == "approvals = []":
            path.write_text(result.stdout, encoding="utf-8")
        else:
            self.append("workflow.toml", "\n" + result.stdout)
        self.assertEqual(self.gate("completed", stage, *args).returncode, 0)

    def test_valid_states_and_history(self):
        result = self.validate("--history", "mina.item")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["states"]["F03"], "proposed")
        self.assertEqual(data["states"]["F01"], "confirmed")
        self.assertEqual(len(data["history"]), 2)

    def test_context_temporal_and_reader(self):
        one = run("settings", "build_context.py", self.root, "c01")
        two = run("settings", "build_context.py", self.root, "c02")
        self.assertEqual(one.returncode, 0, one.stderr)
        self.assertEqual(two.returncode, 0, two.stderr)
        self.assertIn("配達員", one.stdout)
        self.assertIn("真鍮の鍵", one.stdout)
        self.assertNotIn("古い地図", one.stdout)
        self.assertNotIn("鍵は観測所へ返した", one.stdout)
        self.assertNotIn("旧職員の署名が読者に見える", one.stdout)
        self.assertIn('"status": "open"', one.stdout)
        self.assertIn('"close_chapter": "c02"', two.stdout)
        self.assertIn("鍵は観測所へ返した", two.stdout)

    def test_unknown_chapter_stops(self):
        self.assertEqual(run("settings", "build_context.py", self.root, "unknown").returncode, 2)

    def test_threads_at(self):
        first = json.loads(self.validate("--threads-at", 10).stdout)
        later = json.loads(self.validate("--threads-at", 20).stdout)
        self.assertEqual(first["threads"][0]["state"], "open")
        self.assertEqual(later["threads"][0]["state"], "paid")

    def test_schema_rejects_boolean_as_time(self):
        p = self.root / "world.toml"
        self.patch("world.toml", p.read_text(encoding="utf-8").replace("at = 10", "at = true"))
        self.assertEqual(self.validate().returncode, 2)

    def test_duplicate_sequence_rejected(self):
        p = self.root / "characters.toml"
        self.patch("characters.toml", p.read_text(encoding="utf-8").replace("seq = 4", "seq = 1"))
        self.assertEqual(self.validate().returncode, 2)

    def test_unapproved_dependency_blocks_retirement(self):
        self.append("decisions.toml", """
[[decisions]]
id = "D03"
seq = 14
evidence = "架空承認"
confirm = []
reject = []
retire = ["F01"]
""")
        self.assertEqual(self.validate().returncode, 2)

    def test_explicit_confirm(self):
        self.append("decisions.toml", """
[[decisions]]
id = "D03"
seq = 14
evidence = "架空承認"
confirm = ["F03"]
reject = []
retire = []
""")
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["states"]["F03"], "confirmed")

    def test_append_guard(self):
        old = Path(self.tmp.name) / "old"
        shutil.copytree(self.root, old)
        p = self.root / "world.toml"
        self.patch("world.toml", p.read_text(encoding="utf-8").replace("観測所の旧職員", "修理工"))
        self.assertEqual(self.validate().returncode, 0)
        self.assertEqual(self.validate("--against", old).returncode, 2)

    def test_gate_requires_prior(self):
        self.assertEqual(self.gate("check", "concept").returncode, 0)
        self.assertEqual(self.gate("check", "outline").returncode, 2)
        self.approve("concept", "A01")
        self.assertEqual(self.gate("check", "outline").returncode, 0)

    def test_gate_staleness_and_chain(self):
        self.approve("concept", "A01")
        self.approve("outline", "A02")
        self.approve("scene", "A03", "c01")
        self.assertEqual(self.gate("check", "draft", "--chapter", "c01").returncode, 0)
        self.patch("workflow/c01/draft.txt", "　試作の文。\n")
        self.approve("draft", "A04", "c01")
        self.patch("workflow/c01/final.txt", "　最終候補。\n")
        self.approve("final", "A05", "c01")
        self.assertEqual(self.validate().returncode, 0)
        self.patch("workflow/concept.md", "変更した企画\n")
        self.assertEqual(self.gate("completed", "final", "--chapter", "c01").returncode, 2)
        self.approve("concept", "A06")
        self.assertEqual(self.gate("completed", "outline").returncode, 2)

    def test_lint_readonly(self):
        p = self.root / "test.txt"
        p.write_text("字下げなし仮置き表現\n「台詞」\n", encoding="utf-8")
        before = p.read_bytes()
        result = run("settings", "check_manuscript.py", self.root, p)
        self.assertEqual(result.returncode, 1)
        findings = json.loads(result.stdout)["findings"]
        self.assertEqual({f["code"] for f in findings}, {"indent", "forbidden"})
        self.assertEqual(len(findings), 2)
        self.assertEqual(before, p.read_bytes())

    def test_lint_empty(self):
        p = self.root / "empty.txt"
        p.write_text("　\n", encoding="utf-8")
        result = run("settings", "check_manuscript.py", self.root, p)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["findings"][0]["code"], "empty")

    def test_readability_counts(self):
        p = self.root / "metrics.txt"
        p.write_text("山、川。\n山を見た。\n", encoding="utf-8")
        result = run("readability", "readability.py", p, "--term", "山")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["nonspace_chars"], 9)
        self.assertEqual(data["mean_sentence_chars"], 4.5)
        self.assertEqual(data["sd_population"], 0.5)
        self.assertEqual(data["repeat_count"], 1)
        self.assertEqual(data["comma_count"], 1)

    def test_readability_empty(self):
        p = self.root / "metrics.txt"
        p.write_text("", encoding="utf-8")
        data = json.loads(run("readability", "readability.py", p).stdout)
        self.assertIsNone(data["mean_sentence_chars"])
        self.assertIsNone(data["char_ratios_percent"]["kanji"])

    def test_diff_pair_and_source_hash(self):
        result = run("revision", "revision.py", "compare", EX / "before.txt", EX / "after.txt")
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["before_sha256"], hashlib.sha256((EX / "before.txt").read_bytes()).hexdigest())
        self.assertTrue(value["blocks"])
        self.assertGreater(value["before_metrics"]["nonspace_chars"], value["after_metrics"]["nonspace_chars"])

    def test_revision_adopt_scope_and_withdraw(self):
        def adopted(narrator="mina"):
            result = run("revision", "revision.py", "adopted", self.history,
                         "--work", "rainbox", "--narrator", narrator, "--register", "narration")
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)["adopted"]
        self.assertEqual(adopted(), [])
        report = json.loads(run("revision", "revision.py", "report", self.history).stdout)
        self.assertEqual(report["patterns"][0]["priority"], "low")
        original = self.history.read_text(encoding="utf-8").replace("decisions = []\n", "")
        self.history.write_text(original + """
[[decisions]]
id = "R01"
work = "rainbox"
narrator = "mina"
register = "narration"
pattern = "combine_observation"
action = "adopt"
evidence = "架空作者の採用承認"
basis = ["O01"]
rule = "既知の物の連続説明に限り、濃度を変えず一文にまとめる"
""", encoding="utf-8")
        self.assertEqual(len(adopted()), 1)
        self.assertEqual(adopted("another"), [])
        with self.history.open("a", encoding="utf-8") as out:
            out.write("""
[[decisions]]
id = "R02"
work = "rainbox"
narrator = "mina"
register = "narration"
pattern = "combine_observation"
action = "withdraw"
evidence = "架空作者の撤回"
basis = []
""")
        self.assertEqual(adopted(), [])

    def test_proof_does_not_mutate(self):
        p = self.root / "proof.txt"
        p.write_text("「封筒と封う筒\n　……雨。雨。\n", encoding="utf-8")
        before = p.read_bytes()
        result = run("proofread", "proof_candidates.py", p, "--variants", EX / "proof-variants.toml")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(len(data["bracket_candidates"]), 1)
        self.assertEqual(len(data["variant_groups"]), 1)
        self.assertEqual(before, p.read_bytes())


if __name__ == "__main__":
    unittest.main()
