using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;

namespace OfficeLive
{
    static class Excel
    {
        public static readonly OfficeApp App = new OfficeApp("excel", "Excel.Application", "Excel", "Workbooks", "ActiveWorkbook");

        const int XlSheetVisible = -1;
        const int MaxNames = 100;
        const int XlCellTypeVisible = 12;
        const int MaxMergeProbes = 1000;
        const int NoCellsFound = unchecked((int)0x800A03EC);
        const int MsoAutoShape = 1;
        const int MsoChart = 3;
        const int MsoComment = 4;
        const int MsoLinkedPicture = 11;
        const int MsoPicture = 13;
        const int MsoTextBox = 17;

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["excel/sheets"] = Sheets;
            routes["excel/range"] = Range;
            routes["excel/selection"] = Selection;
            routes["excel/comments"] = Comments;
            routes["excel/find"] = Find;
            routes["excel/charts"] = ChartList;
            routes["excel/shapes"] = Shapes;
            routes["excel/image"] = Image;
        }

        static string Address(object range)
        {
            return (string)Com.Get(range, "Address", false, false);
        }

        static object Sheets(Request req)
        {
            object book = App.Open(App.Attach(), req);
            List<object> sheets = new List<object>();
            foreach (object ws in Com.Each(Com.Get(book, "Worksheets")))
            {
                object used = Com.Get(ws, "UsedRange");
                List<object> tables = new List<object>();
                foreach (object t in Com.Each(Com.Get(ws, "ListObjects")))
                    tables.Add(Json.Obj("name", Com.Str(t, "Name"), "range", Address(Com.Get(t, "Range"))));
                sheets.Add(Json.Obj("name", Com.Str(ws, "Name"), "index", Com.Int(ws, "Index"),
                                    "visible", Com.Int(ws, "Visible") == XlSheetVisible, "used_range", Address(used),
                                    "rows", Com.Int(used, "Rows", "Count"), "cols", Com.Int(used, "Columns", "Count"),
                                    "tables", tables, "filter", Filter(ws)));
            }
            List<object> names = new List<object>();
            foreach (object n in Com.Each(Com.Get(book, "Names")))
            {
                if (names.Count == MaxNames) break;
                if (Com.Bool(n, "Visible")) names.Add(Json.Obj("name", Com.Str(n, "Name"), "refers_to", Com.Str(n, "RefersTo")));
            }
            return Json.Obj("doc", Com.Str(book, "Name"), "active_sheet", Com.Str(book, "ActiveSheet", "Name"),
                            "sheets", sheets, "names", names);
        }

        // The AutoFilter range, and whether a criterion is hiding rows right now.
        static object Filter(object ws)
        {
            if (!Com.Bool(ws, "AutoFilterMode")) return null;
            return Json.Obj("range", Address(Com.Walk(ws, "AutoFilter", "Range")), "active", Com.Bool(ws, "FilterMode"));
        }

        static object Range(Request req)
        {
            object book = App.Open(App.Attach(), req);
            string sheetName = req.Get("sheet");
            object ws = sheetName == null ? Com.Get(book, "ActiveSheet") : Sheet(book, sheetName);
            string address = req.Get("range");
            object range;
            if (address == null)
            {
                range = Com.Get(ws, "UsedRange");
            }
            else
            {
                try
                {
                    range = Com.Get(ws, "Range", address);
                }
                catch (COMException)
                {
                    throw new OfficeError(400, "bad_request", "Not a valid range on this sheet: " + address);
                }
            }
            Dictionary<string, object> result = Read(range, req);
            result["doc"] = Com.Str(book, "Name");
            result["sheet"] = Com.Str(ws, "Name");
            return result;
        }

        // Notes (the yellow boxes) and threaded comments of every worksheet.
        static object Comments(Request req)
        {
            object book = App.Open(App.Attach(), req);
            List<object> comments = new List<object>();
            foreach (object ws in Com.Each(Com.Get(book, "Worksheets")))
            {
                string sheet = Com.Str(ws, "Name");
                foreach (object note in Com.Each(Com.Get(ws, "Comments")))
                    comments.Add(Json.Obj("sheet", sheet, "cell", Address(Com.Get(note, "Parent")), "kind", "note",
                                          "author", Com.Str(note, "Author"), "text", (string)Com.Get(note, "Text")));
                foreach (object thread in Com.Each(Com.Get(ws, "CommentsThreaded")))
                {
                    List<object> replies = new List<object>();
                    foreach (object r in Com.Each(Com.Get(thread, "Replies")))
                        replies.Add(Json.Obj("author", Com.Str(r, "Author", "Name"), "text", (string)Com.Get(r, "Text")));
                    comments.Add(Json.Obj("sheet", sheet, "cell", Address(Com.Get(thread, "Parent")), "kind", "thread",
                                          "author", Com.Str(thread, "Author", "Name"), "text", (string)Com.Get(thread, "Text"),
                                          "resolved", Com.Bool(thread, "Resolved"), "replies", replies));
                }
            }
            bool truncated = comments.Count > Limit.Items;
            if (truncated) comments.RemoveRange(Limit.Items, comments.Count - Limit.Items);
            return Json.Obj("doc", Com.Str(book, "Name"), "comments", comments, "truncated", truncated);
        }

        // Scans cell values here instead of calling Range.Find, which would overwrite the options
        // of the user's Find dialog.
        static object Find(Request req)
        {
            object book = App.Open(App.Attach(), req);
            string q = req.Need("q");
            int max = req.Int("max", 50, 1, Limit.Items);
            StringComparison how = req.Flag("match_case") ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            List<object> matches = new List<object>();
            bool truncated = false;
            foreach (object ws in Worksheets(book, req))
            {
                object used = Com.Get(ws, "UsedRange");
                int top = Com.Int(used, "Row");
                int left = Com.Int(used, "Column");
                object raw = Com.Get(used, "Value");
                object[,] grid = raw as object[,] ?? new object[,] { { raw } };
                // Arrays from COM are 1-based, the one built here is 0-based.
                int r0 = grid.GetLowerBound(0);
                int c0 = grid.GetLowerBound(1);
                for (int r = r0; r <= grid.GetUpperBound(0) && !truncated; r++)
                {
                    for (int c = c0; c <= grid.GetUpperBound(1); c++)
                    {
                        object value = Cell(grid[r, c]);
                        if (value == null || Convert.ToString(value, CultureInfo.InvariantCulture).IndexOf(q, how) < 0) continue;
                        if (matches.Count == max)
                        {
                            truncated = true;
                            break;
                        }
                        matches.Add(Json.Obj("sheet", Com.Str(ws, "Name"), "cell", ColumnName(left + c - c0) + (top + r - r0), "value", value));
                    }
                }
                if (truncated) break;
            }
            return Json.Obj("doc", Com.Str(book, "Name"), "matches", matches, "truncated", truncated);
        }

        static IEnumerable Worksheets(object book, Request req)
        {
            string only = req.Get("sheet");
            return only == null ? Com.Each(Com.Get(book, "Worksheets")) : new[] { Sheet(book, only) };
        }

        static object ChartList(Request req)
        {
            object book = App.Open(App.Attach(), req);
            List<object> charts = new List<object>();
            foreach (object ws in Worksheets(book, req))
            {
                object objects = Com.Get(ws, "ChartObjects");
                int count = Com.Int(objects, "Count");
                for (int i = 1; i <= count; i++)
                {
                    object holder = Com.Get(objects, "Item", i);
                    Dictionary<string, object> chart = Charts.Describe(Com.Get(holder, "Chart"));
                    chart["sheet"] = Com.Str(ws, "Name");
                    chart["name"] = Com.Str(holder, "Name");
                    chart["anchor"] = Address(Com.Get(holder, "TopLeftCell")) + ":" + Address(Com.Get(holder, "BottomRightCell"));
                    charts.Add(chart);
                }
            }
            return Json.Obj("doc", Com.Str(book, "Name"), "charts", charts);
        }

        // Pictures, text boxes and drawing shapes. Charts and comment boxes have their own readers.
        static object Shapes(Request req)
        {
            object book = App.Open(App.Attach(), req);
            List<object> shapes = new List<object>();
            foreach (object ws in Worksheets(book, req))
            {
                foreach (object s in Com.Each(Com.Get(ws, "Shapes")))
                {
                    int type = Com.Int(s, "Type");
                    if (type == MsoChart || type == MsoComment) continue;
                    bool picture = type == MsoPicture || type == MsoLinkedPicture;
                    string text = (type == MsoAutoShape || type == MsoTextBox) && Com.Bool(s, "TextFrame2", "HasText")
                        ? Com.Str(s, "TextFrame2", "TextRange", "Text").Replace('\r', '\n') : null;
                    shapes.Add(Json.Obj("sheet", Com.Str(ws, "Name"), "name", Com.Str(s, "Name"), "kind", picture ? "picture" : "shape",
                                        "alt", Com.Str(s, "AlternativeText"), "cell", Address(Com.Get(s, "TopLeftCell")), "text", text));
                }
            }
            bool truncated = shapes.Count > Limit.Items;
            if (truncated) shapes.RemoveRange(Limit.Items, shapes.Count - Limit.Items);
            return Json.Obj("doc", Com.Str(book, "Name"), "shapes", shapes, "truncated", truncated);
        }

        static object Image(Request req)
        {
            object book = App.Open(App.Attach(), req);
            string name = req.Need("chart");
            foreach (object ws in Worksheets(book, req))
            {
                object objects = Com.Get(ws, "ChartObjects");
                int count = Com.Int(objects, "Count");
                for (int i = 1; i <= count; i++)
                {
                    object holder = Com.Get(objects, "Item", i);
                    if (!OfficeApp.Same(name, Com.Str(holder, "Name"))) continue;
                    object chart = Com.Get(holder, "Chart");
                    return Picture.Exported(delegate(string path) { Com.Get(chart, "Export", path); });
                }
            }
            throw new OfficeError(409, "chart_not_found", "No chart named " + name + ". List them with excel charts.");
        }

        static object Sheet(object book, string name)
        {
            foreach (object ws in Com.Each(Com.Get(book, "Worksheets")))
                if (OfficeApp.Same(name, Com.Str(ws, "Name"))) return ws;
            throw new OfficeError(409, "sheet_not_found", "The workbook has no worksheet named " + name + ".");
        }

        static object Selection(Request req)
        {
            object app = App.Attach();
            App.Active(app);
            // RangeSelection is the cell range even while a shape or chart is selected.
            object range = Com.Walk(app, "ActiveWindow", "RangeSelection");
            Dictionary<string, object> result = Read(range, req);
            result["doc"] = Com.Str(range, "Worksheet", "Parent", "Name");
            result["sheet"] = Com.Str(range, "Worksheet", "Name");
            return result;
        }

        // Values come in one call for the block. `display` asks for the text each cell shows, which
        // Excel only gives one cell at a time.
        static Dictionary<string, object> Read(object range, Request req)
        {
            bool display = req.Flag("display");
            if (display && req.Flag("formulas")) throw new OfficeError(400, "bad_request", "display and formulas cannot be combined.");
            int max = req.Int("max_cells", 2000, 1, 50000);
            int rows = Com.Int(range, "Rows", "Count");
            int cols = Com.Int(range, "Columns", "Count");
            int takeCols = Math.Min(cols, max);
            int takeRows = Math.Max(1, Math.Min(rows, max / takeCols));
            bool truncated = takeRows < rows || takeCols < cols;
            object part = truncated ? Com.Get(range, "Resize", takeRows, takeCols) : range;
            object cells = Com.Get(part, "Cells");

            object[,] grid = null;
            object single = null;
            if (!display)
            {
                single = Com.Get(part, req.Flag("formulas") ? "Formula" : "Value");
                grid = single as object[,];
            }
            List<List<object>> values = new List<List<object>>();
            // Arrays from COM are 1-based.
            for (int r = 1; r <= takeRows; r++)
            {
                List<object> row = new List<object>();
                for (int c = 1; c <= takeCols; c++)
                    row.Add(Cell(display ? Com.Str(Com.Get(cells, "Item", r, c), "Text") : grid == null ? single : grid[r, c]));
                values.Add(row);
            }

            List<object> hiddenRows = new List<object>();
            List<object> hiddenCols = new List<object>();
            if (!AllVisible(part, takeRows * takeCols))
            {
                for (int r = 1; r <= takeRows; r++)
                {
                    object row = Com.Get(Com.Get(part, "Rows"), "Item", r);
                    if (Com.Bool(row, "EntireRow", "Hidden")) hiddenRows.Add(Com.Int(row, "Row"));
                }
                for (int c = 1; c <= takeCols; c++)
                {
                    object col = Com.Get(Com.Get(part, "Columns"), "Item", c);
                    if (Com.Bool(col, "EntireColumn", "Hidden")) hiddenCols.Add(ColumnName(Com.Int(col, "Column")));
                }
            }
            return Json.Obj("range", Address(part), "total_rows", rows, "total_cols", cols, "truncated", truncated, "values", values,
                            "merged", Merged(part, cells, values), "hidden_rows", hiddenRows, "hidden_cols", hiddenCols);
        }

        static bool AllVisible(object part, int count)
        {
            // SpecialCells on a single cell searches the whole sheet instead.
            if (count == 1) return !Com.Bool(part, "EntireRow", "Hidden") && !Com.Bool(part, "EntireColumn", "Hidden");
            try
            {
                object visible = Com.Get(part, "SpecialCells", XlCellTypeVisible);
                return Com.Int(visible, "Areas", "Count") == 1 && Address(visible) == Address(part);
            }
            catch (COMException e)
            {
                if (e.ErrorCode != NoCellsFound) throw;
                return false; // every cell is hidden
            }
        }

        // Addresses of the merged areas that touch the block, or null when it has too many empty
        // cells to check. Only the first cell of a merged area holds a value, so every other
        // member reads as empty.
        static List<object> Merged(object part, object cells, List<List<object>> values)
        {
            List<object> areas = new List<object>();
            object any = Com.Get(part, "MergeCells");
            if (any is bool && !(bool)any) return areas;
            int top = Com.Int(part, "Row");
            int left = Com.Int(part, "Column");
            int rows = values.Count;
            int cols = values[0].Count;
            bool[,] covered = new bool[rows, cols];
            int probes = 0;
            bool one = rows * cols == 1;
            for (int r = 0; r < rows; r++)
            {
                for (int c = 0; c < cols; c++)
                {
                    if (covered[r, c] || values[r][c] != null && !one) continue;
                    if (++probes > MaxMergeProbes) return null;
                    object cell = Com.Get(cells, "Item", r + 1, c + 1);
                    if (!Com.Bool(cell, "MergeCells")) continue;
                    object area = Com.Get(cell, "MergeArea");
                    areas.Add(Address(area));
                    int r0 = Com.Int(area, "Row") - top;
                    int c0 = Com.Int(area, "Column") - left;
                    int r1 = r0 + Com.Int(area, "Rows", "Count");
                    int c1 = c0 + Com.Int(area, "Columns", "Count");
                    for (int i = Math.Max(0, r0); i < Math.Min(rows, r1); i++)
                        for (int j = Math.Max(0, c0); j < Math.Min(cols, c1); j++) covered[i, j] = true;
                }
            }
            return areas;
        }

        static string ColumnName(int column)
        {
            string name = "";
            for (; column > 0; column = (column - 1) / 26) name = (char)('A' + (column - 1) % 26) + name;
            return name;
        }

        static object Cell(object v)
        {
            if (v is DateTime) return ((DateTime)v).ToString("s");
            if (v is int) return ErrorText((int)v); // Value returns a cell error as its CVErr code
            if (v is string && ((string)v).Length == 0) return null;
            return v;
        }

        static string ErrorText(int code)
        {
            switch (code)
            {
                case -2146826281: return "#DIV/0!";
                case -2146826246: return "#N/A";
                case -2146826259: return "#NAME?";
                case -2146826288: return "#NULL!";
                case -2146826252: return "#NUM!";
                case -2146826265: return "#REF!";
                case -2146826273: return "#VALUE!";
                default: return "#ERROR(" + code + ")";
            }
        }
    }
}
