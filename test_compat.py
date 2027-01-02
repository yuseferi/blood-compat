import os
import tempfile
import unittest

import compat
from compat import FAIL, PASS, UNKNOWN

A, B, C = "0.0.20", "0.0.21", "0.0.22"


class Verdict(unittest.TestCase):
    def of(self, *statuses):
        return compat.verdict(list(zip((A, B, C), statuses)))

    def test_kinds(self):
        self.assertEqual(self.of(PASS, PASS, PASS), ("works", None))
        self.assertEqual(self.of(PASS, PASS, FAIL), ("broke", C))
        self.assertEqual(self.of(PASS, FAIL, FAIL), ("broke", B))
        self.assertEqual(self.of(FAIL, PASS, PASS), ("needs", B))
        self.assertEqual(self.of(FAIL, PASS, FAIL), ("broke", C))
        self.assertEqual(self.of(FAIL, FAIL, FAIL), ("fails", None))

    def test_a_setup_problem_is_never_called_a_break(self):
        self.assertEqual(self.of(PASS, PASS, UNKNOWN), ("unknown", None))
        self.assertEqual(self.of(UNKNOWN, PASS, PASS), ("works", None))
        self.assertEqual(self.of(PASS, UNKNOWN, FAIL), ("broke", C))


class Judge(unittest.TestCase):
    def test_only_a_compiler_verdict_is_a_failure(self):
        self.assertEqual(compat.judge(0, "ok: check"), PASS)
        self.assertEqual(compat.judge(1, "[check] rejected type_mismatch: x\n"), FAIL)
        self.assertEqual(compat.judge(1, "error: package.lock: stale"), UNKNOWN)
        self.assertEqual(compat.judge(-1, "timed out after 240 s"), UNKNOWN)


class Inputs(unittest.TestCase):
    def test_repos(self):
        text = '''{"projects": [
          {"url": "https://github.com/a/b", "category": "Libraries"},
          {"url": "https://github.com/A/B/tree/main/x", "category": "Programs"},
          {"url": "https://github.com/c/d.blood", "category": "Tooling"},
          {"url": "https://github.com/anomalyco/blood", "category": "Programs"},
          {"url": "https://example.com/a/b", "category": "Libraries"},
          {"url": "https://github.com/e/f", "category": "Articles"}]}'''
        self.assertEqual(compat.repos_from(text), ["a/b", "c/d.blood"])
        self.assertEqual(compat.repos_from("a/b\nhttps://github.com/c/d.git\n"), ["a/b", "c/d"])

    def test_root_and_pin(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(compat.find_root(d))
            for folder in ("deep/er", "app", "vendor"):
                os.makedirs(os.path.join(d, folder))
                with open(os.path.join(d, folder, "package.blood"), "w") as f:
                    f.write('Package {\n    toolchain: "0.0.21"\n}\n')
            self.assertEqual(compat.find_root(d), "app")
            self.assertEqual(compat.pin_of(os.path.join(d, "app")), "0.0.21")

    def test_projects_get_no_tokens(self):
        os.environ["GITHUB_TOKEN"] = "secret"
        with tempfile.TemporaryDirectory() as d:
            self.assertNotIn("secret", compat.clean_env(d, A, "/t").values())


class Report(unittest.TestCase):
    def test_groups_and_escapes(self):
        run = lambda *s: [{"version": v, "status": x, "error": "" if x == PASS else "a | `b`"} for v, x in zip((A, B), s)]
        project = lambda repo, runs, **k: {"repo": repo, "commit": "abc", "pin": A, "runs": runs, **k}
        text = compat.render({"versions": [A, B], "date": "2026-12-25", "target": "linux-x86_64", "projects": [
            project("o/good", run(PASS, PASS)), project("o/bad", run(PASS, FAIL)),
            project("o/gone", [], note="could not clone")]})
        self.assertIn("| Broke with a newer version | 1 |", text)
        self.assertIn("| [o/bad](https://github.com/o/bad/tree/abc) | 0.0.20 | 0.0.21 | `a \\| 'b'` |", text)
        self.assertIn("`could not clone`", text)
        self.assertNotIn("partial coverage", text)

    def test_partial_coverage(self):
        def project(name, *statuses):
            errors = {PASS: "", FAIL: "rejected", UNKNOWN: "timeout"}
            runs = [{"version": v, "status": s, "error": errors[s]} for v, s in zip((A, B, C), statuses)]
            return {"repo": name, "commit": "abc", "pin": None, "runs": runs}

        text = compat.render({"versions": [A, B, C], "date": "2026-12-25", "target": "linux-x86_64", "projects": [
            project("o/ok", PASS, PASS, PASS), project("o/bad", FAIL, FAIL, FAIL),
            project("o/later", UNKNOWN, PASS, PASS), project("o/middle", PASS, UNKNOWN, PASS),
            project("o/last", UNKNOWN, UNKNOWN, FAIL),
            project("o/broke", PASS, UNKNOWN, FAIL), project("o/newer", FAIL, UNKNOWN, PASS),
            project("o/pending", PASS, PASS, UNKNOWN), project("o/short", PASS, PASS)]})
        self.assertIn("| Pass on every version | 1 |", text)
        self.assertIn("| Fail on every version | 1 |", text)
        self.assertIn("| Pass (partial coverage) | 2 |", text)
        self.assertIn("| Fail (partial coverage) | 1 |", text)
        self.assertIn("| [o/later](https://github.com/o/later/tree/abc) | - | 0.0.20 | `timeout` |", text)
        self.assertIn("| [o/middle](https://github.com/o/middle/tree/abc) | - | 0.0.21 | `timeout` |", text)
        self.assertIn("| [o/last](https://github.com/o/last/tree/abc) | - | 0.0.20, 0.0.21 | `rejected` |", text)
        self.assertIn("| Broke with a newer version | 1 |", text)
        self.assertIn("| Need a newer version | 1 |", text)
        self.assertIn("| Could not be judged | 2 |", text)


if __name__ == "__main__":
    unittest.main()
