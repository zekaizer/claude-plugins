"""Integration test against real Office. Run inside WSL2 on a Windows machine:

1. In the Windows desktop session: powershell -ExecutionPolicy Bypass -File tests\\fixtures.ps1
2. In WSL: python3 -m unittest -v tests/test_integration.py

It runs `setup` itself, into a temporary home.
"""

import functools
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "scripts" / "office-live"
HANGUL = "한글"
HOME = None
POWERSHELL = shutil.which("powershell.exe") or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def run(*args, **env):
    proc = subprocess.run([str(CLI), "--home", HOME.name, *args], capture_output=True, text=True, timeout=240, env={**os.environ, **env})
    return proc.returncode, proc.stdout, proc.stderr


def windows(*args):
    subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", *args], check=True, timeout=120, stdin=subprocess.DEVNULL, capture_output=True)


def suspend(name, *flags):
    script = subprocess.check_output(["wslpath", "-w", str(ROOT / "tests" / "suspend.ps1")], text=True).strip()
    windows("-File", script, "-Name", name, *flags)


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


@functools.lru_cache(maxsize=None)
def rich(app):
    """`doc=` argument naming the app's rich fixture document, the one that is not active."""
    docs = next(a for a in ok("list")["apps"] if a["app"] == app)["documents"]
    return "doc=" + next(d["name"] for d in docs if not d["active"])


def png(*args):
    """Runs an image command and returns the (width, height) of the PNG it saved."""
    got = ok(*args)
    data = Path(got["path"]).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) != got["bytes"]:
        raise AssertionError(f"{args} did not save a PNG of {got['bytes']} bytes at {got['path']}")
    return struct.unpack(">II", data[16:24])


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

    def test_exports_leave_no_file_on_the_windows_side(self):
        png("ppt", "image", "index=1")
        scratch = Path(Path(HOME.name, "config").read_text().strip(), "tmp")
        self.assertEqual(list(scratch.iterdir()), [])

    def test_starts_on_demand_after_stop_with_a_new_token(self):
        first = ok("health")["pid"]
        _, token = endpoint()
        run("stop")
        self.assertNotEqual(ok("health")["pid"], first)
        self.assertNotEqual(endpoint()[1], token)

    def test_burst_of_parallel_reads(self):
        # The daemon serves one request at a time, so the last caller waits for the 39 before it.
        def outline(_):
            code, out, err = run("word", "outline", OFFICE_LIVE_TIMEOUT="180")
            self.assertEqual(code, 0, out + err)
            return json.loads(out)

        with ThreadPoolExecutor(20) as pool:
            results = list(pool.map(outline, range(40)))
        self.assertTrue(all(len(r["headings"]) == 3 for r in results))

    def test_recovers_from_a_killed_daemon(self):
        first = ok("health")["pid"]
        windows("-Command", "Stop-Process -Name office-live-daemon -Force")
        time.sleep(1)
        self.assertTrue(Path(Path(HOME.name, "config").read_text().strip(), "endpoint").exists())
        started = time.monotonic()
        self.assertNotEqual(ok("health")["pid"], first)
        self.assertLess(time.monotonic() - started, 20)

    def test_survives_malformed_oversized_and_silent_clients(self):
        ok("health")
        port, _ = endpoint()
        for junk in (b"\x00garbage\r\n\r\n", b"GET /" + b"a" * 20000):
            with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
                try:
                    s.sendall(junk)
                    s.recv(100)
                except OSError:
                    pass  # the daemon dropped the connection
        with socket.create_connection(("127.0.0.1", port), timeout=10):
            self.assertIn("pid", ok("health"))

    def test_hung_office_times_out_the_caller_and_turns_others_away(self):
        pid = ok("health")["pid"]
        suspend("WINWORD")
        try:
            with ThreadPoolExecutor(1) as pool:
                stuck = pool.submit(run, "word", "outline", OFFICE_LIVE_TIMEOUT="35")
                time.sleep(25)
                started = time.monotonic()
                code, out, _ = run("health")
                self.assertEqual((code, json.loads(out)["error"]["code"]), (1, "not_responding"))
                self.assertLess(time.monotonic() - started, 10)
                code, out, err = stuck.result()
                self.assertEqual((code, json.loads(out)["error"]["code"]), (1, "timeout"), err)
        finally:
            suspend("WINWORD", "-Resume")
        # The daemon still has to finish the call that Word left hanging.
        deadline = time.monotonic() + 30
        while run("health")[0] != 0 and time.monotonic() < deadline:
            time.sleep(1)
        # It is the same daemon: a timeout must not have restarted it.
        self.assertEqual(ok("health")["pid"], pid)
        self.assertEqual(len(ok("word", "outline")["headings"]), 3)


class Arguments(unittest.TestCase):
    def test_unknown_parameter_is_refused(self):
        self.assertEqual(fail("word", "text", "max_char=10"), "bad_request")
        self.assertEqual(fail("word", "selection", "doc=Document1"), "bad_request")
        self.assertEqual(fail("list", "verbose=1"), "bad_request")

    def test_numbers_out_of_bounds(self):
        for args in (("word", "text", "max_chars=0"), ("word", "text", "offset=abc"), ("excel", "range", "max_cells=50001"), ("ppt", "image", "width=99")):
            self.assertEqual(fail(*args), "bad_request", args)

    def test_offset_past_the_end_reads_nothing(self):
        page = ok("word", "text", "offset=99999999")
        self.assertEqual((page["text"], page["next"], page["offset"]), ("", None, page["end"]))

    def test_non_ascii_argument(self):
        code, out, _ = run("word", "outline", f"doc={HANGUL}.docx")
        error = json.loads(out)["error"]
        self.assertEqual((code, error["code"]), (1, "document_not_found"))
        self.assertIn(HANGUL, error["message"])


class Listing(unittest.TestCase):
    def test_lists_unsaved_documents_of_all_three_apps(self):
        apps = {a["app"]: a for a in ok("list")["apps"]}
        self.assertEqual(set(apps), {"word", "excel", "powerpoint"})
        for app in apps.values():
            self.assertTrue(app["running"])
            self.assertEqual([d["active"] for d in app["documents"]].count(True), 1)
            self.assertEqual(len(app["documents"]), 2)
            for doc in app["documents"]:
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

    def test_sections_end_at_the_next_heading_of_the_same_or_a_higher_level(self):
        outline = ok("word", "outline", rich("word"))
        one, detail, two = outline["headings"]
        self.assertEqual([(h["level"], h["text"]) for h in (one, detail, two)], [(1, "Part One"), (2, "Detail"), (1, "Part Two")])
        self.assertEqual((one["end"], detail["end"], two["end"]), (two["offset"], two["offset"], outline["end"]))
        section = ok("word", "text", rich("word"), f"offset={detail['offset']}", f"end={detail['end']}")
        self.assertTrue(section["text"].startswith("Detail\n[equation@"))
        self.assertNotIn("Part Two", section["text"])
        self.assertIsNone(section["next"])

    def test_text_reads_as_the_final_document(self):
        page = ok("word", "text", rich("word"))
        text = page["text"]
        self.assertIn("Intro paragraph with deleted ADDED here.\n", text)
        self.assertIn("1. First item\n2. Second item\n", text)
        self.assertIn("Sentence with footnote.[^1]\nLink here.\n", text)
        self.assertEqual(page["footnotes"], [{"mark": "[^1]", "text": "Footnote body"}])

    def test_equations_and_pictures_leave_a_marker(self):
        text = ok("word", "text", rich("word"))["text"]
        self.assertRegex(text, r"\[equation@\d+: [^\]\n]*\U0001d44e[^\]\n]*\]\n")
        self.assertRegex(text, r"\[image@\d+: Architecture diagram alt\]")

    def test_empty_and_merged_table_cells(self):
        text = ok("word", "text", rich("word"))["text"]
        self.assertIn("Before table\n\tb\tc\nd\t\t\nBetween tables\n", text)
        self.assertIn("r1c1 r1c2\tr1c3\nr2c1\tr2c2\tr2c3 r3c3\nr3c1\tr3c2\t\nAfter table.\n", text)

    def test_stories_outside_the_main_text(self):
        stories = [(s["kind"], s["text"]) for s in ok("word", "stories", rich("word"))["stories"]]
        self.assertIn(("header", "Header text"), stories)
        self.assertIn(("text_box", "Text box content"), stories)

    def test_comments(self):
        (comment,) = ok("word", "comments", rich("word"))["comments"]
        self.assertEqual((comment["anchor"], comment["text"], comment["resolved"], comment["replies"]), ("Sentence with footnote.", "Comment body", False, []))
        outline = ok("word", "outline", rich("word"))
        self.assertEqual((outline["comments"], outline["revisions"]), (1, 2))

    def test_revisions(self):
        got = ok("word", "revisions", rich("word"))
        self.assertEqual([(r["type"], r["text"]) for r in got["revisions"]], [("deleted", "WORD "), ("inserted", "ADDED ")])
        self.assertFalse(got["tracking"])

    def test_find_gives_offsets_that_text_accepts(self):
        (match,) = ok("word", "find", rich("word"), "q=FOOTNOTE")["matches"]
        self.assertEqual(match["context"], "Sentence with footnote.")
        at = ok("word", "text", rich("word"), f"offset={match['offset']}", f"end={match['end']}")
        self.assertEqual(at["text"], "footnote")
        self.assertEqual(ok("word", "find", rich("word"), "q=FOOTNOTE", "match_case=1")["matches"], [])

    def test_find_stops_at_max(self):
        got = ok("word", "find", "q=Line", "max=5")
        self.assertEqual(([m["context"] for m in got["matches"]], got["truncated"]), ([f"Line {n}" for n in range(1, 6)], True))

    def test_find_needs_a_query(self):
        self.assertEqual(fail("word", "find"), "bad_request")

    def test_shapes(self):
        shapes = ok("word", "shapes", rich("word"))["shapes"]
        marker = re.search(r"\[image@(\d+):", ok("word", "text", rich("word"))["text"])
        self.assertEqual([(s["offset"], s["alt"]) for s in shapes if s["kind"] == "inline"], [(int(marker.group(1)), "Architecture diagram alt")])
        self.assertEqual([s["text"] for s in shapes if s["kind"] == "floating"], ["Text box content"])

    def test_image_of_a_range(self):
        two = ok("word", "outline", rich("word"))["headings"][2]
        width, height = png("word", "image", rich("word"), "offset=0", f"end={two['offset']}", "width=600")
        self.assertEqual(width, 600)
        self.assertGreater(height, 100)

    def test_image_needs_a_range_inside_the_document(self):
        self.assertEqual(fail("word", "image", rich("word")), "bad_request")
        self.assertEqual(fail("word", "image", rich("word"), "offset=5", "end=5"), "bad_request")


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

    def test_display_text(self):
        got = ok("excel", "range", rich("excel"), "range=A1:D3", "display=1")
        self.assertEqual(
            got["values"],
            [["Name", "Share", "Date", "Amount"], ["Alice", "15.3%", "2026-12-01", "$1,234.50"], ["Bob", "25.0%", "2026-12-02", "$80.00"]],
        )

    def test_hidden_rows_and_merged_cells(self):
        got = ok("excel", "range", rich("excel"))
        self.assertEqual(got["range"], "A1:G5")
        self.assertEqual(got["values"][1], ["Alice", 0.153, "2026-12-01T00:00:00", 1234.5, None, None, None])
        self.assertEqual(got["values"][0][5:], ["Merged", None])
        self.assertEqual((got["hidden_rows"], got["hidden_cols"], got["merged"]), ([4], [], ["F1:G2"]))
        plain = ok("excel", "range", "sheet=Data")
        self.assertEqual((plain["hidden_rows"], plain["hidden_cols"], plain["merged"]), ([], [], []))

    def test_sheets_report_the_filter(self):
        self.assertEqual(ok("excel", "sheets", rich("excel"))["sheets"][0]["filter"], {"range": "A1:D5", "active": True})
        self.assertIsNone(ok("excel", "sheets")["sheets"][0]["filter"])

    def test_comments(self):
        note, thread = ok("excel", "comments", rich("excel"))["comments"]
        self.assertEqual((note["sheet"], note["cell"], note["kind"], note["text"]), ("Report", "A2", "note", "Legacy note"))
        self.assertEqual((thread["cell"], thread["kind"], thread["text"], thread["replies"]), ("A3", "thread", "Threaded comment", []))

    def test_find(self):
        self.assertEqual(ok("excel", "find", "q=widget")["matches"], [{"sheet": "Data", "cell": "A2", "value": "Widget"}])
        self.assertEqual([m["cell"] for m in ok("excel", "find", "q=2", "sheet=Data")["matches"]], ["B2", "C2", "C3"])
        self.assertEqual(ok("excel", "find", "q=widget", "match_case=1")["matches"], [])

    def test_charts_carry_their_data(self):
        (chart,) = ok("excel", "charts", rich("excel"))["charts"]
        self.assertEqual((chart["sheet"], chart["type"], chart["title"]), ("Report", "column", "Share by name"))
        self.assertEqual(chart["series"], [{"name": "Share", "values": [0.153, 0.25, 0.4], "categories": ["Alice", "Bob", "Dave"]}])
        width, height = png("excel", "image", rich("excel"), f"chart={chart['name']}")
        self.assertGreater(min(width, height), 100)

    def test_image_of_an_unknown_chart(self):
        self.assertEqual(fail("excel", "image", rich("excel"), "chart=Nope"), "chart_not_found")

    def test_shapes_list_pictures(self):
        shapes = ok("excel", "shapes", rich("excel"))["shapes"]
        self.assertEqual([(s["kind"], s["alt"], s["sheet"]) for s in shapes], [("picture", "Sheet picture alt", "Report")])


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

    def test_outline_levels_and_placeholders(self):
        shapes = ok("ppt", "slide", rich("powerpoint"), "index=1")["shapes"]
        self.assertEqual([(s["placeholder"], s["text"]) for s in shapes[:2]], [("title", "Rich title"), ("body", "Top A\n\tChild A1\nTop B")])
        self.assertEqual([(s["kind"], s["alt"]) for s in shapes[2:]], [("picture", "Slide picture alt")])

    def test_connectors_and_smartart(self):
        shapes = ok("ppt", "slide", rich("powerpoint"), "index=2")["shapes"]
        by_text = {s["text"]: s["name"] for s in shapes if s["text"]}
        (link,) = [s for s in shapes if s["kind"] == "connector"]
        self.assertEqual((link["from"], link["to"]), (by_text["Box A"], by_text["Box B"]))
        (diagram,) = [s for s in shapes if s["kind"] == "smartart"]
        self.assertEqual(diagram["nodes"], [{"level": 1, "text": f"Node {n}"} for n in range(1, 6)])

    def test_image_of_a_slide_and_of_a_shape(self):
        self.assertEqual(png("ppt", "image", rich("powerpoint"), "index=2", "width=640"), (640, 360))
        picture = ok("ppt", "slide", rich("powerpoint"), "index=1")["shapes"][2]["name"]
        self.assertGreater(min(png("ppt", "image", rich("powerpoint"), "index=1", f"shape={picture}")), 10)

    def test_image_errors_come_as_json(self):
        self.assertEqual(fail("ppt", "image", rich("powerpoint"), "index=9"), "slide_not_found")
        self.assertEqual(fail("ppt", "image", rich("powerpoint"), "index=1", "shape=Nope"), "shape_not_found")

    def test_sections(self):
        slides = ok("ppt", "slides", rich("powerpoint"))["slides"]
        self.assertEqual([(s["index"], s["section"]) for s in slides], [(1, "Intro"), (2, "Body")])
        self.assertEqual([s["section"] for s in ok("ppt", "slides")["slides"]], [None, None])

    def test_comments(self):
        (comment,) = ok("ppt", "comments", rich("powerpoint"))["comments"]
        self.assertEqual((comment["slide"], comment["text"], comment["replies"]), (1, "Comment text", []))

    def test_find(self):
        (match,) = ok("ppt", "find", rich("powerpoint"), "q=child")["matches"]
        self.assertEqual((match["slide"], match["context"]), (1, "Child A1"))
        (note,) = ok("ppt", "find", "q=speaker")["matches"]
        self.assertEqual((note["slide"], note["shape"]), (2, "notes"))


if __name__ == "__main__":
    unittest.main()
