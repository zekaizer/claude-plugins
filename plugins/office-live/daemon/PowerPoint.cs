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

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["ppt/slides"] = Slides;
            routes["ppt/slide"] = Slide;
            routes["ppt/selection"] = Selection;
        }

        static string Clean(string raw)
        {
            return raw == null ? "" : raw.Replace('\r', '\n').Replace('\v', '\n');
        }

        static string FrameText(object shape)
        {
            return Clean(Com.Str(shape, "TextFrame", "TextRange", "Text"));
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
            foreach (object s in Com.Each(Com.Get(pres, "Slides")))
                slides.Add(Json.Obj("index", Com.Int(s, "SlideIndex"), "title", Title(s), "hidden", Com.Bool(s, "SlideShowTransition", "Hidden")));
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

            string notes = "";
            object placeholders = Com.Walk(slide, "NotesPage", "Shapes", "Placeholders");
            if (Com.Int(placeholders, "Count") >= NotesBodyPlaceholder)
                notes = FrameText(Com.Get(placeholders, "Item", NotesBodyPlaceholder));

            return Json.Obj("doc", Com.Str(pres, "Name"), "index", index, "title", Title(slide), "shapes", shapes, "notes", notes);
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
            if (text != null) into.Add(Json.Obj("name", Com.Str(shape, "Name"), "text", text));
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
