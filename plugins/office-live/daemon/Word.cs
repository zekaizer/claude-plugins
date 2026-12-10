using System;
using System.Collections.Generic;
using System.Text;

namespace OfficeLive
{
    // Reads go through Range objects only. Selection is read but never moved, and nothing is activated.
    static class Word
    {
        public static readonly OfficeApp App = new OfficeApp("word", "Word.Application", "Word", "Documents", "ActiveDocument");

        const int WdGoToHeading = 11;
        const int WdGoToNext = 2;
        const int BodyTextLevel = 10;
        const int MaxHeadings = 500;
        const int MaxHeadingText = 200;
        const int WdRevisionDelete = 2;
        const int WdRevisionMovedFrom = 14;
        const int WdListBullet = 2;
        const int WdListPictureBullet = 6;
        const int WdFindStop = 0;
        const int MsoAutoShape = 1;
        const int MsoCallout = 2;
        const int MsoFreeform = 5;
        const int MsoTextBox = 17;
        const int MaxFindText = 255;

        // Replaces the document positions [At, Resume) with Insert.
        sealed class Edit
        {
            public int At;
            public int Resume;
            public string Insert;
        }

        sealed class Table
        {
            public int Start;
            public int End;
            public int Columns; // 0 when the grid is irregular and row ends are guessed
            public int Mark; // cell and row marks seen so far
            public bool AfterMark;
        }

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["word/outline"] = Outline;
            routes["word/text"] = Text;
            routes["word/selection"] = Selection;
            routes["word/stories"] = Stories;
            routes["word/comments"] = Comments;
            routes["word/revisions"] = Revisions;
            routes["word/find"] = Find;
            routes["word/shapes"] = Shapes;
            routes["word/image"] = Image;
        }

        static object Outline(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            List<Dictionary<string, object>> headings = new List<Dictionary<string, object>>();
            bool truncated = false;

            // GoTo(next heading) from the start skips a heading that is the very first paragraph.
            object first = Com.Get(Com.Get(doc, "Paragraphs"), "Item", 1);
            int pos = -1;
            if (Com.Int(first, "OutlineLevel") < BodyTextLevel)
            {
                headings.Add(Heading(first, 0));
                pos = 0;
            }
            object range = Com.Get(doc, "Range", 0, 0);
            while (true)
            {
                range = Com.Get(range, "GoTo", WdGoToHeading, WdGoToNext);
                int start = Com.Int(range, "Start");
                if (start <= pos) break; // no further heading: GoTo stays where it was
                object para = Com.Get(Com.Get(range, "Paragraphs"), "Item", 1);
                if (Com.Int(para, "OutlineLevel") >= BodyTextLevel) break; // a document without headings lands on body text
                if (headings.Count == MaxHeadings)
                {
                    truncated = true;
                    break;
                }
                headings.Add(Heading(para, start));
                pos = start;
            }

            // A section runs to the next heading of the same or a higher level.
            int end = Com.Int(doc, "Content", "End");
            for (int i = 0; i < headings.Count; i++)
            {
                int j = i + 1;
                while (j < headings.Count && (int)headings[j]["level"] > (int)headings[i]["level"]) j++;
                headings[i]["end"] = j < headings.Count ? headings[j]["offset"] : end;
            }
            return Json.Obj("doc", Com.Str(doc, "Name"), "end", end, "headings", headings, "truncated", truncated,
                            "comments", Com.Int(doc, "Comments", "Count"), "revisions", Com.Int(doc, "Revisions", "Count"));
        }

        static Dictionary<string, object> Heading(object para, int offset)
        {
            string text = Clean(Com.Str(para, "Range", "Text")).Trim();
            if (text.Length > MaxHeadingText) text = text.Substring(0, MaxHeadingText);
            return Json.Obj("level", Com.Int(para, "OutlineLevel"), "text", text, "offset", offset);
        }

        static object Text(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            int end = Com.Int(doc, "Content", "End");
            int limit = Math.Min(end, req.Int("end", int.MaxValue, 0, int.MaxValue));
            int from = Math.Min(limit, req.Int("offset", 0, 0, int.MaxValue));
            int max = req.Int("max_chars", 8000, 1, 100000);
            int to = (int)Math.Min((long)limit, (long)from + max);
            if (to < limit)
            {
                // End the page on a paragraph boundary so a table row or a sentence is not split,
                // unless a single paragraph is longer than the page.
                object at = Com.Get(doc, "Range", to, to);
                int paraStart = Com.Int(Com.Get(Com.Get(at, "Paragraphs"), "Item", 1), "Range", "Start");
                if (paraStart > from) to = paraStart;
            }
            List<object> notes = new List<object>();
            string text = Render(doc, from, to, notes);
            return Json.Obj("doc", Com.Str(doc, "Name"), "offset", from, "next", to < limit ? (object)to : null,
                            "end", end, "text", text, "footnotes", notes);
        }

        static object Selection(Request req)
        {
            object app = App.Attach();
            object doc = App.Active(app);
            object sel = Com.Get(app, "Selection");
            int start = Com.Int(sel, "Start");
            int end = Com.Int(sel, "End");
            int to = Math.Min(end, start + req.Int("max_chars", 8000, 1, 100000));
            List<object> notes = new List<object>();
            string text = Render(doc, start, to, notes);
            return Json.Obj("doc", Com.Str(doc, "Name"), "start", start, "end", end, "truncated", to < end, "text", text, "footnotes", notes);
        }

        // Headers, footers and text boxes: text that is on the page but outside the main story.
        static object Stories(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            int max = req.Int("max_chars", 2000, 1, 100000);
            List<object> stories = new List<object>();
            HashSet<string> seen = new HashSet<string>();
            foreach (object first in Com.Each(Com.Get(doc, "StoryRanges")))
            {
                for (object story = first; story != null; story = Com.Get(story, "NextStoryRange"))
                {
                    string kind = StoryKind(Com.Int(story, "StoryType"));
                    if (kind == null) continue;
                    string text = Clean(Com.Str(story, "Text")).Trim();
                    // Every section repeats its header and footer.
                    if (text.Length == 0 || !seen.Add(kind + "\n" + text)) continue;
                    bool truncated = text.Length > max;
                    stories.Add(Json.Obj("kind", kind, "text", truncated ? text.Substring(0, max) : text, "truncated", truncated));
                }
            }
            return Json.Obj("doc", Com.Str(doc, "Name"), "stories", stories);
        }

        static object Comments(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            List<object> comments = new List<object>();
            bool truncated = false;
            foreach (object c in Com.Each(Com.Get(doc, "Comments")))
            {
                if (Com.Get(c, "Ancestor") != null) continue; // a reply, reported under its parent
                if (comments.Count == Limit.Items)
                {
                    truncated = true;
                    break;
                }
                // Enumerating Replies of a comment without any yields the comment itself; indexing does not.
                List<object> replies = new List<object>();
                object thread = Com.Get(c, "Replies");
                int count = Com.Int(thread, "Count");
                for (int i = 1; i <= count; i++) replies.Add(Said(Com.Get(thread, "Item", i)));
                Dictionary<string, object> comment = Said(c);
                comment["offset"] = Com.Int(c, "Scope", "Start");
                comment["anchor"] = Limit.Chars(Clean(Com.Str(c, "Scope", "Text")).Trim(), Limit.Snippet);
                comment["resolved"] = Com.Bool(c, "Done");
                comment["replies"] = replies;
                comments.Add(comment);
            }
            return Json.Obj("doc", Com.Str(doc, "Name"), "comments", comments, "truncated", truncated);
        }

        static Dictionary<string, object> Said(object comment)
        {
            return Json.Obj("author", Com.Str(comment, "Author"), "date", ((DateTime)Com.Get(comment, "Date")).ToString("s"),
                            "text", Clean(Com.Str(comment, "Range", "Text")).Trim());
        }

        static object Revisions(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            List<object> revisions = new List<object>();
            bool truncated = false;
            foreach (object rev in Com.Each(Com.Get(doc, "Revisions")))
            {
                if (revisions.Count == Limit.Items)
                {
                    truncated = true;
                    break;
                }
                object span = Com.Get(rev, "Range");
                revisions.Add(Json.Obj("type", RevisionKind(Com.Int(rev, "Type")), "author", Com.Str(rev, "Author"),
                                       "date", ((DateTime)Com.Get(rev, "Date")).ToString("s"), "offset", Com.Int(span, "Start"),
                                       "text", Limit.Chars(Clean(Com.Str(span, "Text")), Limit.Snippet)));
            }
            return Json.Obj("doc", Com.Str(doc, "Name"), "tracking", Com.Bool(doc, "TrackRevisions"), "revisions", revisions, "truncated", truncated);
        }

        static string RevisionKind(int type)
        {
            switch (type)
            {
                case 1: return "inserted";
                case WdRevisionDelete: return "deleted";
                case WdRevisionMovedFrom: return "moved_from";
                case 15: return "moved_to";
                default: return "other"; // formatting, style and table-structure changes
            }
        }

        // Searches the main text. Find runs on a Range, so the user's selection and Find dialog stay as they are.
        static object Find(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            string q = req.Need("q");
            if (q.Length > MaxFindText) throw new OfficeError(400, "bad_request", "q must be at most " + MaxFindText + " characters.");
            int max = req.Int("max", 20, 1, Limit.Items);
            bool matchCase = req.Flag("match_case");
            int end = Com.Int(doc, "Content", "End");
            List<object> matches = new List<object>();
            bool truncated = false;
            int pos = 0;
            while (pos < end)
            {
                // Execute narrows the range to the match. "^" starts a special code in Word's find text.
                object range = Com.Get(doc, "Range", pos, end);
                bool found = (bool)Com.Get(Com.Get(range, "Find"), "Execute", q.Replace("^", "^^"), matchCase, false, false, false, false, true, WdFindStop);
                if (!found) break;
                int start = Com.Int(range, "Start");
                int stop = Com.Int(range, "End");
                if (stop <= pos) break;
                if (matches.Count == max)
                {
                    truncated = true;
                    break;
                }
                string context = Clean(Com.Str(Com.Get(Com.Get(range, "Paragraphs"), "Item", 1), "Range", "Text")).Trim();
                matches.Add(Json.Obj("offset", start, "end", stop, "context", Limit.Chars(context, Limit.Snippet)));
                pos = stop;
            }
            return Json.Obj("doc", Com.Str(doc, "Name"), "matches", matches, "truncated", truncated);
        }

        // Pictures and drawing shapes. `offset` is where an inline one sits or a floating one is anchored.
        static object Shapes(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            List<object> shapes = new List<object>();
            foreach (object s in Com.Each(Com.Get(doc, "InlineShapes")))
                shapes.Add(Json.Obj("kind", "inline", "offset", Com.Int(s, "Range", "Start"), "name", null, "alt", Com.Str(s, "AlternativeText"), "text", null));
            foreach (object s in Com.Each(Com.Get(doc, "Shapes")))
            {
                // Asking a line or a picture for its text frame fails.
                int type = Com.Int(s, "Type");
                bool canHoldText = type == MsoAutoShape || type == MsoCallout || type == MsoFreeform || type == MsoTextBox;
                string text = canHoldText && Com.Bool(s, "TextFrame", "HasText") ? Clean(Com.Str(s, "TextFrame", "TextRange", "Text")).Trim() : null;
                shapes.Add(Json.Obj("kind", "floating", "offset", Com.Int(s, "Anchor", "Start"), "name", Com.Str(s, "Name"),
                                    "alt", Com.Str(s, "AlternativeText"), "text", text));
            }
            bool truncated = shapes.Count > Limit.Items;
            if (truncated) shapes.RemoveRange(Limit.Items, shapes.Count - Limit.Items);
            return Json.Obj("doc", Com.Str(doc, "Name"), "shapes", shapes, "truncated", truncated);
        }

        // Renders [offset, end) the way Word lays it out. Word hands the rendering over in memory.
        static object Image(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            int limit = Com.Int(doc, "Content", "End");
            req.Need("offset");
            int from = req.Int("offset", 0, 0, int.MaxValue);
            int to = req.Int("end", from + 1, 0, int.MaxValue);
            if (from >= to || to > limit) throw new OfficeError(400, "bad_request", "Give offset < end <= " + limit + ".");
            byte[] emf = (byte[])Com.Get(Com.Get(doc, "Range", from, to), "EnhMetaFileBits");
            return Picture.FromMetafile(emf, req.Int("width", 1200, 100, 4000));
        }

        static string StoryKind(int storyType)
        {
            switch (storyType)
            {
                case 5: return "text_box";
                case 6: case 7: case 10: return "header";
                case 8: case 9: case 11: return "footer";
                default: return null; // main text, notes and comments have their own readers
            }
        }

        // Text of [from, to) as the final document reads: tracked deletions are left out, list labels
        // are put back, and notes, pictures and equations leave a marker.
        // Range.Text is fetched piecewise between the positions to patch - its indexes do not map to
        // document positions, because a field takes more positions than its result has characters.
        static string Render(object doc, int from, int to, List<object> notes)
        {
            if (from >= to) return "";
            object range = Com.Get(doc, "Range", from, to);
            List<Edit> edits = new List<Edit>();
            foreach (object rev in Com.Each(Com.Get(range, "Revisions")))
            {
                int type = Com.Int(rev, "Type");
                if (type == WdRevisionDelete || type == WdRevisionMovedFrom) edits.Add(Span(Com.Get(rev, "Range"), ""));
            }
            foreach (object para in Com.Each(Com.Get(range, "ListParagraphs")))
            {
                object format = Com.Walk(para, "Range", "ListFormat");
                int type = Com.Int(format, "ListType");
                string label = type == WdListBullet || type == WdListPictureBullet ? "-" : Com.Str(format, "ListString");
                if (string.IsNullOrEmpty(label)) continue;
                int at = Com.Int(para, "Range", "Start");
                edits.Add(new Edit { At = at, Resume = at, Insert = new string(' ', 2 * (Com.Int(format, "ListLevelNumber") - 1)) + label + " " });
            }
            Notes(range, "Footnotes", "[^", edits, notes);
            Notes(range, "Endnotes", "[^e", edits, notes);
            foreach (object shape in Com.Each(Com.Get(range, "InlineShapes")))
            {
                int at = Com.Int(shape, "Range", "Start");
                edits.Add(new Edit { At = at, Resume = at + 1, Insert = "[image@" + at + ": " + Com.Str(shape, "AlternativeText") + "]" });
            }
            foreach (object math in Com.Each(Com.Get(range, "OMaths")))
            {
                // The text of a built-up equation has lost its structure (a superscript reads as a plain digit).
                object r = Com.Get(math, "Range");
                edits.Add(Span(r, "[equation@" + Com.Int(r, "Start") + ": " + Flat(Com.Str(r, "Text")) + "]"));
            }
            List<Table> tables = new List<Table>();
            foreach (object t in Com.Each(Com.Get(range, "Tables")))
            {
                object span = Com.Get(t, "Range");
                Table table = new Table { Start = Com.Int(span, "Start"), End = Com.Int(span, "End") };
                if (Com.Bool(t, "Uniform") && Com.Int(t, "Tables", "Count") == 0)
                {
                    table.Columns = Com.Int(t, "Columns", "Count");
                    if (table.Start < from) table.Mark = Marks(Com.Str(Com.Get(doc, "Range", table.Start, from), "Text"));
                }
                tables.Add(table);
                // No piece may straddle a table boundary.
                edits.Add(new Edit { At = table.Start, Resume = table.Start, Insert = "" });
                edits.Add(new Edit { At = table.End, Resume = table.End, Insert = "" });
            }

            edits.RemoveAll(delegate(Edit e) { return e.Resume <= from && e.At < from || e.At >= to; });
            foreach (Edit e in edits)
            {
                if (e.At < from) e.At = from;
                if (e.Resume > to) e.Resume = to;
            }
            edits.Sort(delegate(Edit a, Edit b) { return a.At != b.At ? a.At.CompareTo(b.At) : a.Resume.CompareTo(b.Resume); });

            StringBuilder sb = new StringBuilder();
            int pos = from;
            foreach (Edit e in edits)
            {
                if (e.At < pos) continue; // inside a span that an earlier edit replaced
                Piece(sb, doc, pos, e.At, tables);
                sb.Append(e.Insert);
                pos = e.Resume;
            }
            Piece(sb, doc, pos, to, tables);
            return sb.ToString();
        }

        static Edit Span(object range, string insert)
        {
            return new Edit { At = Com.Int(range, "Start"), Resume = Com.Int(range, "End"), Insert = insert };
        }

        static void Notes(object range, string collection, string open, List<Edit> edits, List<object> notes)
        {
            foreach (object note in Com.Each(Com.Get(range, collection)))
            {
                string mark = open + Com.Int(note, "Index") + "]";
                int at = Com.Int(note, "Reference", "Start");
                edits.Add(new Edit { At = at, Resume = at + 1, Insert = mark });
                notes.Add(Json.Obj("mark", mark, "text", Clean(Com.Str(note, "Range", "Text")).Trim()));
            }
        }

        static void Piece(StringBuilder sb, object doc, int from, int to, List<Table> tables)
        {
            if (from >= to) return;
            string raw = Com.Str(Com.Get(doc, "Range", from, to), "Text") ?? "";
            Table table = tables.Find(delegate(Table t) { return t.Start <= from && from < t.End; });
            if (table == null)
            {
                sb.Append(Clean(raw));
                return;
            }
            // Word ends a cell with CR+BEL and a row with one more CR+BEL. Rows become lines, cells
            // tab-separated fields, and a paragraph break inside a cell a space.
            for (int i = 0; i < raw.Length; i++)
            {
                char c = raw[i];
                if (c == '\r' && i + 1 < raw.Length && raw[i + 1] == '\a')
                {
                    // Without a regular grid the last mark of a run is taken as the row end, which
                    // misplaces a row that starts with an empty cell.
                    bool more = i + 3 < raw.Length && raw[i + 2] == '\r' && raw[i + 3] == '\a';
                    bool rowEnd = table.Columns > 0 ? table.Mark % (table.Columns + 1) == table.Columns : table.AfterMark && !more;
                    // The row mark follows the mark of the row's last cell and takes its place.
                    if (rowEnd && sb.Length > 0 && sb[sb.Length - 1] == '\t') sb[sb.Length - 1] = '\n';
                    else sb.Append(rowEnd ? '\n' : '\t');
                    table.Mark++;
                    table.AfterMark = true;
                    i++;
                    continue;
                }
                table.AfterMark = false;
                if (c == '\r' || c == '\v' || c == '\f') sb.Append(' ');
                else if (c == '\t' || c >= ' ') sb.Append(c);
            }
        }

        static int Marks(string raw)
        {
            int n = 0;
            for (int i = raw.IndexOf("\r\a", StringComparison.Ordinal); i >= 0; i = raw.IndexOf("\r\a", i + 2, StringComparison.Ordinal)) n++;
            return n;
        }

        static string Clean(string raw)
        {
            if (raw == null) return "";
            StringBuilder sb = new StringBuilder(raw.Length);
            foreach (char c in raw)
            {
                if (c == '\r' || c == '\v' || c == '\f') sb.Append('\n');
                else if (c == '\n' || c == '\t' || c >= ' ') sb.Append(c);
                // other control characters are anchors for pictures, fields and notes
            }
            return sb.ToString();
        }

        static string Flat(string raw)
        {
            StringBuilder sb = new StringBuilder();
            foreach (char c in raw ?? "") if (c >= ' ') sb.Append(c);
            return sb.ToString();
        }
    }
}
