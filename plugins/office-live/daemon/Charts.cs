using System;
using System.Collections.Generic;

namespace OfficeLive
{
    // Excel and PowerPoint expose the same Chart object.
    static class Charts
    {
        const int MaxPoints = 500;

        public static Dictionary<string, object> Describe(object chart)
        {
            List<object> series = new List<object>();
            object all = Com.Get(chart, "SeriesCollection");
            int count = Com.Int(all, "Count");
            for (int i = 1; i <= count; i++)
            {
                object s = Com.Get(all, "Item", i);
                series.Add(Json.Obj("name", Com.Str(s, "Name"), "values", Points(Com.Get(s, "Values")), "categories", Points(Com.Get(s, "XValues"))));
            }
            return Json.Obj("type", Kind(Com.Int(chart, "ChartType")), "title", Com.Bool(chart, "HasTitle") ? Com.Str(chart, "ChartTitle", "Text") : null,
                            "series", series);
        }

        static List<object> Points(object raw)
        {
            List<object> points = new List<object>();
            foreach (object v in (Array)raw)
            {
                if (points.Count == MaxPoints) break;
                points.Add(v is DateTime ? ((DateTime)v).ToString("s") : v);
            }
            return points;
        }

        // XlChartType; the less common ones come back as their number.
        static string Kind(int type)
        {
            switch (type)
            {
                case 51: return "column";
                case 52: return "column_stacked";
                case 57: return "bar";
                case 58: return "bar_stacked";
                case 4: case 65: return "line";
                case 5: return "pie";
                case -4120: return "doughnut";
                case 1: case 76: return "area";
                case -4169: return "scatter";
                case 15: return "bubble";
                case -4151: return "radar";
                default: return type.ToString();
            }
        }
    }
}
