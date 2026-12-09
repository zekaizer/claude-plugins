"""Integration test against real Office. Run inside WSL2 on a Windows machine:

1. In the Windows desktop session: powershell -ExecutionPolicy Bypass -File tests\\fixtures.ps1
2. In WSL: python3 -m unittest -v tests/test_integration.py

It runs `setup` itself, into a temporary home.
"""

import json
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "scripts" / "office-live"
HANGUL = "한글"
HOME = None


def run(*args):
    proc = subprocess.run([str(CLI), "--home", HOME.name, *args], capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def ok(*args):
    code, out, err = run(*args)
    if code != 0:
        raise AssertionError(f"{args} exited {code}: {out} {err}")
    return json.loads(out)


def fail(*args):
    code, out, err = run(*args)
    if code != 1:
        raise AssertionError(f"{args} exited {code}, expected 1: {out} {err}")
    return json.loads(out)["error"]["code"]


def setUpModule():
    global HOME
    HOME = tempfile.TemporaryDirectory()
    code, out, err = run("setup")
    if code != 0:
        raise RuntimeError(f"setup failed: {out} {err}")


def tearDownModule():
    run("stop")
    HOME.cleanup()


def endpoint():
    port, token, _version = Path(Path(HOME.name, "config").read_text().strip(), "endpoint").read_text().split()
    return int(port), token


class Daemon(unittest.TestCase):
    def test_health_reports_the_plugin_version(self):
        version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
        self.assertEqual(ok("health")["version"], version)

    def test_wrong_token_is_refused(self):
        ok("health")
        port, _ = endpoint()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/list", headers={"X-Office-Live-Token": "wrong"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()

    def test_unknown_endpoint(self):
        self.assertEqual(fail("word", "nope"), "unknown_endpoint")

    def test_starts_on_demand_after_stop_with_a_new_token(self):
        first = ok("health")["pid"]
        _, token = endpoint()
        run("stop")
        self.assertNotEqual(ok("health")["pid"], first)
        self.assertNotEqual(endpoint()[1], token)

    def test_burst_of_parallel_reads(self):
        with ThreadPoolExecutor(20) as pool:
            results = list(pool.map(lambda _: ok("word", "outline"), range(40)))
        self.assertTrue(all(len(r["headings"]) == 3 for r in results))


class Listing(unittest.TestCase):
    def test_lists_unsaved_documents_of_all_three_apps(self):
        apps = {a["app"]: a for a in ok("list")["apps"]}
        self.assertEqual(set(apps), {"word", "excel", "powerpoint"})
        for app in apps.values():
            self.assertTrue(app["running"])
            self.assertEqual(len(app["documents"]), 1)
            doc = app["documents"][0]
            self.assertTrue(doc["active"])
            self.assertFalse(doc["saved"])
            self.assertIsNone(doc["path"])


class Word(unittest.TestCase):
    def test_outline(self):
        headings = ok("word", "outline")["headings"]
        self.assertEqual([(h["level"], h["text"]) for h in headings], [(1, "Alpha"), (2, f"Beta {HANGUL}"), (1, "Gamma")])
        self.assertEqual(headings[0]["offset"], 0)

    def test_text_from_a_heading_offset(self):
        beta = ok("word", "outline")["headings"][1]
        text = ok("word", "text", f"offset={beta['offset']}", "max_chars=60")["text"]
        self.assertTrue(text.startswith(f"Beta {HANGUL}\nSecond body paragraph.\n"))

    def test_text_pages_cover_the_document_once(self):
        chunks, offset = [], 0
        while offset is not None:
            page = ok("word", "text", f"offset={offset}", "max_chars=500")
            self.assertLessEqual(len(page["text"]), 600)
            chunks.append(page["text"])
            offset = page["next"]
        self.assertGreater(len(chunks), 3)
        lines = "".join(chunks).split("\n")
        self.assertEqual(lines[:2], ["Alpha", "First body paragraph."])
        self.assertEqual([line for line in lines if line.startswith("Line ")], [f"Line {n}" for n in range(1, 301)])

    def test_table_cells_come_as_tab_separated_rows(self):
        end = ok("word", "text", "max_chars=100")["end"]
        tail = ok("word", "text", f"offset={end - 40}")["text"]
        self.assertIn("A1\tB1\nA2\tB2\n", tail)

    def test_selection(self):
        sel = ok("word", "selection")
        self.assertEqual(sel["text"], "First body paragraph.\n")

    def test_unknown_document(self):
        self.assertEqual(fail("word", "outline", "doc=nope.docx"), "document_not_found")

    def test_reading_does_not_move_the_selection(self):
        before = ok("word", "selection")
        ok("word", "text", "offset=200", "max_chars=300")
        ok("word", "outline")
        self.assertEqual(ok("word", "selection"), before)


class Excel(unittest.TestCase):
    def test_sheets(self):
        sheets = ok("excel", "sheets")["sheets"]
        self.assertEqual([s["name"] for s in sheets], ["Data", "Empty"])
        self.assertEqual((sheets[0]["used_range"], sheets[0]["rows"], sheets[0]["cols"]), ("A1:C4", 4, 3))

    def test_used_range_values(self):
        got = ok("excel", "range", "sheet=Data")
        self.assertEqual(got["range"], "A1:C4")
        self.assertFalse(got["truncated"])
        self.assertEqual(
            got["values"],
            [
                ["Item", "Qty", "Double"],
                ["Widget", 21, 42],
                [HANGUL, "#DIV/0!", "2026-12-10T00:00:00"],
                [True, None, None],
            ],
        )

    def test_formulas(self):
        got = ok("excel", "range", "sheet=Data", "range=B2:C3", "formulas=1")
        self.assertEqual(got["values"], [["21", "=B2*2"], ["=1/0", "=DATE(2026,12,10)"]])

    def test_cell_cap_truncates_whole_rows(self):
        got = ok("excel", "range", "sheet=Data", "max_cells=6")
        self.assertEqual((got["range"], got["truncated"], len(got["values"])), ("A1:C2", True, 2))
        self.assertEqual((got["total_rows"], got["total_cols"]), (4, 3))

    def test_selection(self):
        sel = ok("excel", "selection")
        self.assertEqual((sel["sheet"], sel["range"], sel["values"]), ("Data", "B2:C2", [[21, 42]]))

    def test_unknown_sheet(self):
        self.assertEqual(fail("excel", "range", "sheet=Nope"), "sheet_not_found")


class PowerPoint(unittest.TestCase):
    def test_slides(self):
        slides = ok("ppt", "slides")["slides"]
        self.assertEqual([(s["index"], s["title"]) for s in slides], [(1, "Deck title"), (2, "Second")])

    def test_slide_text_and_notes(self):
        slide = ok("ppt", "slide", "index=2")
        self.assertEqual([s["text"] for s in slide["shapes"]], ["Second", f"Bullet one\nBullet {HANGUL}"])
        self.assertEqual(slide["notes"], "Speaker note")

    def test_slide_defaults_to_the_one_on_screen(self):
        self.assertEqual(ok("ppt", "slide")["index"], 2)
        self.assertEqual(ok("ppt", "selection")["slide"], 2)

    def test_slide_out_of_range(self):
        self.assertEqual(fail("ppt", "slide", "index=9"), "slide_not_found")


if __name__ == "__main__":
    unittest.main()
