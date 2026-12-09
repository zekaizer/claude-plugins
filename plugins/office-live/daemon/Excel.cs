using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace OfficeLive
{
    static class Excel
    {
        public static readonly OfficeApp App = new OfficeApp("excel", "Excel.Application", "Excel", "Workbooks", "ActiveWorkbook");

        const int XlSheetVisible = -1;
        const int MaxNames = 100;

        public static void Register(Dictionary<string, Handler> routes)
        {
            routes["excel/sheets"] = Sheets;
            routes["excel/range"] = Range;
            routes["excel/selection"] = Selection;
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
                                    "tables", tables));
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

        // Fetches the block in one call: a cell-by-cell loop costs one cross-process call per cell.
        static Dictionary<string, object> Read(object range, Request req)
        {
            int max = req.Int("max_cells", 2000, 1, 50000);
            int rows = Com.Int(range, "Rows", "Count");
            int cols = Com.Int(range, "Columns", "Count");
            int takeCols = Math.Min(cols, max);
            int takeRows = Math.Max(1, Math.Min(rows, max / takeCols));
            bool truncated = takeRows < rows || takeCols < cols;
            object part = truncated ? Com.Get(range, "Resize", takeRows, takeCols) : range;
            object raw = Com.Get(part, req.Flag("formulas") ? "Formula" : "Value");

            List<object> values = new List<object>();
            object[,] grid = raw as object[,];
            if (grid == null)
            {
                values.Add(new List<object> { Cell(raw) });
            }
            else
            {
                // Arrays from COM are 1-based.
                for (int r = 1; r <= takeRows; r++)
                {
                    List<object> row = new List<object>();
                    for (int c = 1; c <= takeCols; c++) row.Add(Cell(grid[r, c]));
                    values.Add(row);
                }
            }
            return Json.Obj("range", Address(part), "total_rows", rows, "total_cols", cols, "truncated", truncated, "values", values);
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
