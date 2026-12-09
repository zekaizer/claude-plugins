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

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["word/outline"] = Outline;
            routes["word/text"] = Text;
            routes["word/selection"] = Selection;
        }

        static object Outline(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            List<object> headings = new List<object>();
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
            return Json.Obj("doc", Com.Str(doc, "Name"), "end", Com.Int(doc, "Content", "End"), "headings", headings, "truncated", truncated);
        }

        static object Heading(object para, int offset)
        {
            string text = Clean(Com.Str(para, "Range", "Text")).Trim();
            if (text.Length > MaxHeadingText) text = text.Substring(0, MaxHeadingText);
            return Json.Obj("level", Com.Int(para, "OutlineLevel"), "text", text, "offset", offset);
        }

        static object Text(Request req)
        {
            object doc = App.Open(App.Attach(), req);
            int end = Com.Int(doc, "Content", "End");
            int from = Math.Min(end, req.Int("offset", 0, 0, int.MaxValue));
            int max = req.Int("max_chars", 8000, 1, 100000);
            int to = (int)Math.Min((long)end, (long)from + max);
            if (to < end)
            {
                // End the page on a paragraph boundary so a table row or a sentence is not split,
                // unless a single paragraph is longer than the page.
                object at = Com.Get(doc, "Range", to, to);
                int paraStart = Com.Int(Com.Get(Com.Get(at, "Paragraphs"), "Item", 1), "Range", "Start");
                if (paraStart > from) to = paraStart;
            }
            string text = from < to ? Com.Str(Com.Get(doc, "Range", from, to), "Text") : "";
            return Json.Obj("doc", Com.Str(doc, "Name"), "offset", from, "next", to < end ? (object)to : null,
                            "end", end, "text", Clean(text));
        }

        static object Selection(Request req)
        {
            object app = App.Attach();
            object doc = App.Active(app);
            object sel = Com.Get(app, "Selection");
            int start = Com.Int(sel, "Start");
            int end = Com.Int(sel, "End");
            int to = Math.Min(end, start + req.Int("max_chars", 8000, 1, 100000));
            string text = start < to ? Com.Str(Com.Get(doc, "Range", start, to), "Text") : "";
            return Json.Obj("doc", Com.Str(doc, "Name"), "start", start, "end", end, "truncated", to < end, "text", Clean(text));
        }

        // Word marks a cell end with CR+BEL and a row end with one more CR+BEL.
        // Rows become lines and cells become tab-separated fields.
        static string Clean(string raw)
        {
            if (raw == null) return "";
            string s = raw.Replace("\r\a\r\a", "\n").Replace("\r\a", "\t");
            StringBuilder sb = new StringBuilder(s.Length);
            foreach (char c in s)
            {
                if (c == '\r' || c == '\v' || c == '\f') sb.Append('\n');
                else if (c == '\n' || c == '\t' || c >= ' ') sb.Append(c);
                // other control characters are anchors for pictures, fields and footnotes
            }
            return sb.ToString();
        }
    }
}
