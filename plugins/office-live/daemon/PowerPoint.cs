using System;
using System.Collections.Generic;
using System.Text;

namespace OfficeLive
{
    static class PowerPoint
    {
        public static readonly OfficeApp App = new OfficeApp("powerpoint", "PowerPoint.Application", "PowerPoint", "Presentations", "ActivePresentation");

        const int MsoGroup = 6;
        const int PpViewSlide = 1;
        const int PpViewNormal = 9;
        const int PpSelectionText = 3;
        const int NotesBodyPlaceholder = 2;
        const int MsoPlaceholder = 14;

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["ppt/slides"] = Slides;
            routes["ppt/slide"] = Slide;
            routes["ppt/selection"] = Selection;
            routes["ppt/comments"] = Comments;
            routes["ppt/find"] = Find;
        }

        static string Clean(string raw)
        {
            return raw == null ? "" : raw.Replace('\r', '\n').Replace('\v', '\n');
        }

        // One line per paragraph, with a tab for each outline level below the first.
        static string FrameText(object shape)
        {
            object range = Com.Walk(shape, "TextFrame", "TextRange");
            int count = Com.Int(Com.Get(range, "Paragraphs"), "Count");
            if (count < 2) return Clean(Com.Str(range, "Text"));
            StringBuilder sb = new StringBuilder();
            for (int i = 1; i <= count; i++)
            {
                object para = Com.Get(range, "Paragraphs", i, 1);
                sb.Append('\t', Com.Int(para, "IndentLevel") - 1).Append(Clean(Com.Str(para, "Text")));
            }
            return sb.ToString();
        }

        static string Placeholder(object shape)
        {
            if (Com.Int(shape, "Type") != MsoPlaceholder) return null;
            switch (Com.Int(shape, "PlaceholderFormat", "Type"))
            {
                case 1: case 3: return "title";
                case 4: return "subtitle";
                case 2: case 7: return "body";
                case 13: return "slide_number";
                case 15: return "footer";
                case 16: return "date";
                default: return "other";
            }
        }

        // Section name of each slide by slide index, null outside any section.
        static string[] Sections(object pres)
        {
            string[] names = new string[Com.Int(pres, "Slides", "Count") + 1];
            object sections = Com.Get(pres, "SectionProperties");
            int count = Com.Int(sections, "Count");
            for (int i = 1; i <= count; i++)
            {
                int first = Convert.ToInt32(Com.Get(sections, "FirstSlide", i));
                int length = Convert.ToInt32(Com.Get(sections, "SlidesCount", i));
                for (int k = 0; k < length; k++) names[first + k] = (string)Com.Get(sections, "Name", i);
            }
            return names;
        }

        static string Title(object slide)
        {
            object shapes = Com.Get(slide, "Shapes");
            return Com.Bool(shapes, "HasTitle") ? FrameText(Com.Get(shapes, "Title")) : null;
        }

        static object Slides(Request req)
        {
            object pres = App.Open(App.Attach(), req);
            List<object> slides = new List<object>();
            string[] sections = Sections(pres);
            foreach (object s in Com.Each(Com.Get(pres, "Slides")))
            {
                int index = Com.Int(s, "SlideIndex");
                slides.Add(Json.Obj("index", index, "title", Title(s), "hidden", Com.Bool(s, "SlideShowTransition", "Hidden"), "section", sections[index]));
            }
            return Json.Obj("doc", Com.Str(pres, "Name"), "slides", slides);
        }

        // The slide shown in the presentation's window, or 0 in a view that shows no single slide.
        static int OnScreen(object pres)
        {
            object windows = Com.Get(pres, "Windows");
            if (Com.Int(windows, "Count") == 0) return 0;
            object window = Com.Get(windows, "Item", 1);
            int view = Com.Int(window, "ViewType");
            if (view != PpViewNormal && view != PpViewSlide) return 0;
            return Com.Int(window, "View", "Slide", "SlideIndex");
        }

        static object Slide(Request req)
        {
            object pres = App.Open(App.Attach(), req);
            int count = Com.Int(pres, "Slides", "Count");
            int index = req.Int("index", 0, 0, int.MaxValue);
            if (index == 0) index = OnScreen(pres);
            if (index < 1 || index > count)
                throw new OfficeError(409, "slide_not_found", "The presentation has " + count + " slides; give index=1.." + count + ".");

            object slide = Com.Get(Com.Get(pres, "Slides"), "Item", index);
            List<object> shapes = new List<object>();
            foreach (object shape in Com.Each(Com.Get(slide, "Shapes"))) Collect(shape, shapes);

            return Json.Obj("doc", Com.Str(pres, "Name"), "index", index, "title", Title(slide), "shapes", shapes, "notes", Notes(slide));
        }

        static string Notes(object slide)
        {
            object placeholders = Com.Walk(slide, "NotesPage", "Shapes", "Placeholders");
            return Com.Int(placeholders, "Count") >= NotesBodyPlaceholder ? FrameText(Com.Get(placeholders, "Item", NotesBodyPlaceholder)) : "";
        }

        static object Comments(Request req)
        {
            object pres = App.Open(App.Attach(), req);
            List<object> comments = new List<object>();
            foreach (object slide in Com.Each(Com.Get(pres, "Slides")))
            {
                foreach (object c in Com.Each(Com.Get(slide, "Comments")))
                {
                    List<object> replies = new List<object>();
                    foreach (object r in Com.Each(Com.Get(c, "Replies"))) replies.Add(Said(r));
                    Dictionary<string, object> comment = Said(c);
                    comment["slide"] = Com.Int(slide, "SlideIndex");
                    comment["replies"] = replies;
                    comments.Add(comment);
                }
            }
            bool truncated = comments.Count > Limit.Items;
            if (truncated) comments.RemoveRange(Limit.Items, comments.Count - Limit.Items);
            return Json.Obj("doc", Com.Str(pres, "Name"), "comments", comments, "truncated", truncated);
        }

        static Dictionary<string, object> Said(object comment)
        {
            return Json.Obj("author", Com.Str(comment, "Author"), "date", ((DateTime)Com.Get(comment, "DateTime")).ToString("s"),
                            "text", Clean(Com.Str(comment, "Text")));
        }

        // Searches shape text and speaker notes of every slide, one line at a time.
        static object Find(Request req)
        {
            object pres = App.Open(App.Attach(), req);
            string q = req.Need("q");
            int max = req.Int("max", 20, 1, Limit.Items);
            StringComparison how = req.Flag("match_case") ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            List<object> matches = new List<object>();
            bool truncated = false;
            foreach (object slide in Com.Each(Com.Get(pres, "Slides")))
            {
                List<object> shapes = new List<object>();
                foreach (object shape in Com.Each(Com.Get(slide, "Shapes"))) Collect(shape, shapes);
                shapes.Add(Json.Obj("name", "notes", "text", Notes(slide)));
                foreach (Dictionary<string, object> shape in shapes)
                {
                    foreach (string line in ((string)shape["text"]).Split('\n'))
                    {
                        if (line.IndexOf(q, how) < 0) continue;
                        if (matches.Count == max)
                        {
                            truncated = true;
                            break;
                        }
                        matches.Add(Json.Obj("slide", Com.Int(slide, "SlideIndex"), "shape", shape["name"], "context", Limit.Chars(line.Trim(), Limit.Snippet)));
                    }
                }
                if (truncated) break;
            }
            return Json.Obj("doc", Com.Str(pres, "Name"), "matches", matches, "truncated", truncated);
        }

        static void Collect(object shape, List<object> into)
        {
            if (Com.Int(shape, "Type") == MsoGroup)
            {
                foreach (object member in Com.Each(Com.Get(shape, "GroupItems"))) Collect(member, into);
                return;
            }
            string text = null;
            if (Com.Bool(shape, "HasTable"))
            {
                StringBuilder sb = new StringBuilder();
                foreach (object row in Com.Each(Com.Walk(shape, "Table", "Rows")))
                {
                    List<string> cells = new List<string>();
                    foreach (object cell in Com.Each(Com.Get(row, "Cells")))
                        cells.Add(FrameText(Com.Get(cell, "Shape")).Replace('\n', ' '));
                    sb.Append(string.Join("\t", cells)).Append('\n');
                }
                text = sb.ToString();
            }
            else if (Com.Bool(shape, "HasTextFrame") && Com.Bool(shape, "TextFrame", "HasText"))
            {
                text = FrameText(shape);
            }
            if (text != null) into.Add(Json.Obj("name", Com.Str(shape, "Name"), "placeholder", Placeholder(shape), "text", text));
        }

        static object Selection(Request req)
        {
            object app = App.Attach();
            object pres = App.Active(app);
            object sel = Com.Walk(app, "ActiveWindow", "Selection");
            int type = Com.Int(sel, "Type");
            string[] kinds = { "none", "slides", "shapes", "text" };
            string text = type == PpSelectionText ? Clean(Com.Str(sel, "TextRange", "Text")) : null;
            int slide = OnScreen(pres);
            return Json.Obj("doc", Com.Str(pres, "Name"), "slide", slide == 0 ? null : (object)slide, "kind", kinds[type], "text", text);
        }
    }
}
