using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using ComTypes = System.Runtime.InteropServices.ComTypes;

namespace OfficeLive
{
    // The first two slots of IDispatch. Nothing past them is called, so they are not declared.
    [ComImport, Guid("00020400-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDispatchInfo
    {
        [PreserveSig] int GetTypeInfoCount(out int count);
        [PreserveSig] int GetTypeInfo(int index, int lcid, out ComTypes.ITypeInfo info);
    }

    sealed class Member
    {
        public string Name;
        public bool Method;
        public bool Readable;
        public int Args;
    }

    sealed class Step
    {
        public string Name;
        public object[] Args;
    }

    // Turns what a COM call returned into JSON values, within the caller's item and character limits.
    sealed class Shaper
    {
        readonly int maxChars;
        int itemsLeft;
        public bool Truncated;

        public Shaper(int maxItems, int maxChars)
        {
            itemsLeft = maxItems;
            this.maxChars = maxChars;
        }

        public bool Take()
        {
            if (itemsLeft == 0)
            {
                Truncated = true;
                return false;
            }
            itemsLeft--;
            return true;
        }

        public object Value(object v)
        {
            if (v == null || v is DBNull) return null;
            string text = v as string;
            if (text != null)
            {
                if (text.Length <= maxChars) return text;
                Truncated = true;
                return text.Substring(0, maxChars);
            }
            if (v.GetType().IsPrimitive || v is decimal) return v;
            if (v is DateTime) return ((DateTime)v).ToString("s", CultureInfo.InvariantCulture);
            Array array = v as Array;
            if (array != null) return array.Rank == 2 ? Rows(array) : Cells(array);
            if (Marshal.IsComObject(v)) return Json.Obj("object", Raw.TypeName(v));
            return Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        List<object> Cells(Array array)
        {
            List<object> cells = new List<object>();
            foreach (object cell in array)
            {
                if (!Take()) break;
                cells.Add(Value(cell));
            }
            return cells;
        }

        // A two-dimensional SAFEARRAY, such as the value of a block of cells, keeps its rows.
        List<object> Rows(Array array)
        {
            List<object> rows = new List<object>();
            for (int r = array.GetLowerBound(0); r <= array.GetUpperBound(0) && !Truncated; r++)
            {
                List<object> row = new List<object>();
                for (int c = array.GetLowerBound(1); c <= array.GetUpperBound(1) && Take(); c++) row.Add(Value(array.GetValue(r, c)));
                rows.Add(row);
            }
            return rows;
        }
    }

    static class Raw
    {
        const int MaxSteps = 32;
        const short FuncFlagRestricted = 1; // the IUnknown and IDispatch members of a dispatch interface
        const int TypeETypeMismatch = unchecked((int)0x80028CA0);
        const ComTypes.INVOKEKIND PropertyGet = ComTypes.INVOKEKIND.INVOKE_PROPERTYGET;
        const ComTypes.INVOKEKIND NotPropertyGet =
            ComTypes.INVOKEKIND.INVOKE_FUNC | ComTypes.INVOKEKIND.INVOKE_PROPERTYPUT | ComTypes.INVOKEKIND.INVOKE_PROPERTYPUTREF;

        static readonly Regex Identifier = new Regex("^[A-Za-z_][A-Za-z0-9_]*$");
        static string[] allowed = new string[0];

        // The ProgIDs the last setup named, one per line. No file: raw access is off.
        public static void Register(Dictionary<string, Handler> routes, string dir)
        {
            string file = Path.Combine(dir, "raw");
            if (File.Exists(file)) allowed = File.ReadAllLines(file);
            routes["raw/list"] = List;
            routes["raw/describe"] = Describe;
            routes["raw/get"] = Get;
        }

        static void NeedEnabled()
        {
            if (allowed.Length == 0)
                throw new OfficeError(403, "raw_disabled", "Raw COM access is off. Only the user can turn it on, with /office-live:setup --raw <ProgID,...>.");
        }

        static object List(Request req)
        {
            NeedEnabled();
            List<object> apps = new List<object>();
            foreach (string progId in allowed)
            {
                bool running = true;
                try
                {
                    Com.Attach(progId, progId);
                }
                catch (OfficeError e)
                {
                    if (e.Code != "app_not_running") throw;
                    running = false;
                }
                apps.Add(Json.Obj("app", progId, "running", running));
            }
            return Json.Obj("apps", apps);
        }

        static object Describe(Request req)
        {
            object target = Target(req);
            string q = req.Get("q");
            string type;
            List<object> members = new List<object>();
            bool truncated = false;
            foreach (Member m in Inspect(target, "the path", out type).Values)
            {
                if (q != null && m.Name.IndexOf(q, StringComparison.OrdinalIgnoreCase) < 0) continue;
                if (members.Count == Limit.Items)
                {
                    truncated = true;
                    break;
                }
                members.Add(Json.Obj("name", m.Name, "kind", m.Method ? "method" : "property", "readable", m.Readable, "args", m.Args));
            }
            return Json.Obj("type", type, "members", members, "truncated", truncated);
        }

        static object Get(Request req)
        {
            object target = Target(req);
            string[] fields = Fields(req);
            Shaper shaper = new Shaper(req.Int("max_items", 100, 1, Limit.Items), req.Int("max_chars", 4000, 1, 100000));
            if (!req.Flag("each"))
                return Json.Obj("value", fields == null ? shaper.Value(target) : Project(target, fields, shaper), "truncated", shaper.Truncated);

            if (!IsObject(target)) throw NotAnObject("each");
            List<object> elements = new List<object>();
            foreach (object element in Com.Each(target))
            {
                if (!shaper.Take()) break;
                elements.Add(fields == null ? shaper.Value(element) : Project(element, fields, shaper));
            }
            return Json.Obj("value", elements, "truncated", shaper.Truncated);
        }

        // The object or value at the end of `path`, starting from the running application `app`.
        static object Target(Request req)
        {
            NeedEnabled();
            string app = req.Need("app");
            if (Array.FindIndex(allowed, delegate(string a) { return OfficeApp.Same(a, app); }) < 0)
                throw new OfficeError(403, "app_not_allowed", app + " is not on the list the user gave to setup. Run raw list to see the list.");
            List<Step> steps = Steps(req.Get("path"));
            object target = Com.Attach(app, app);
            for (int i = 0; i < steps.Count; i++)
                target = Read(target, steps[i].Name, steps[i].Args, "step " + (i + 1) + " (" + steps[i].Name + ")");
            return target;
        }

        static List<Step> Steps(string json)
        {
            List<Step> steps = new List<Step>();
            if (json == null) return steps;
            object[] list;
            try
            {
                list = new JavaScriptSerializer().DeserializeObject(json) as object[];
            }
            catch (ArgumentException)
            {
                list = null;
            }
            catch (InvalidOperationException)
            {
                list = null;
            }
            if (list == null || list.Length > MaxSteps) throw BadPath();
            foreach (object item in list)
            {
                object[] parts = item as object[];
                if (parts == null || parts.Length == 0 || !(parts[0] is string) || !Identifier.IsMatch((string)parts[0])) throw BadPath();
                Step step = new Step();
                step.Name = (string)parts[0];
                step.Args = new object[parts.Length - 1];
                for (int i = 1; i < parts.Length; i++)
                {
                    object arg = parts[i];
                    if (arg is decimal) arg = (double)(decimal)arg; // how the parser returns a number with a fraction
                    else if (!(arg is string || arg is int || arg is bool || arg is double)) throw BadPath();
                    step.Args[i - 1] = arg;
                }
                steps.Add(step);
            }
            return steps;
        }

        static OfficeError BadPath()
        {
            return new OfficeError(400, "bad_request",
                "path must be a JSON list of at most " + MaxSteps + " steps, each a list of a member name followed by its arguments " +
                "(strings, numbers or booleans), for example [[\"ActiveWorkbook\"],[\"Worksheets\"],[\"Item\",1],[\"Name\"]].");
        }

        static string[] Fields(Request req)
        {
            string fields = req.Get("fields");
            if (fields == null) return null;
            string[] names = fields.Split(',');
            foreach (string name in names)
                if (!Identifier.IsMatch(name)) throw new OfficeError(400, "bad_request", "fields must be property names separated by commas.");
            return names;
        }

        static object Project(object target, string[] fields, Shaper shaper)
        {
            Dictionary<string, object> row = new Dictionary<string, object>();
            foreach (string field in fields)
            {
                try
                {
                    row[field] = shaper.Value(Read(target, field, new object[0], field));
                }
                catch (OfficeError e)
                {
                    // One property that this object lacks must not hide the others, nor the other elements.
                    row[field] = Json.Obj("error", e.Code);
                }
            }
            return row;
        }

        // Reads one property. The type information must bind the name to a readable property, and the
        // call goes to the member id of that binding. The property-get flag is not enough: honouring
        // it is up to the server, and Excel runs a method called with it.
        // Type information is a proxy to the server, so its members are not enumerated here: that
        // costs two calls each, seconds for an application object.
        static object Read(object target, string name, object[] args, string where)
        {
            if (!IsObject(target)) throw NotAnObject(where);
            ComTypes.ITypeInfo info = TypeInfo(target);
            if (info == null) throw NoTypeInfo(where);
            ComTypes.ITypeComp names;
            info.GetTypeComp(out names);
            int id, declared;
            if ((Bind(names, name, PropertyGet, out id, out declared) & PropertyGet) == 0)
            {
                ComTypes.INVOKEKIND other = Bind(names, name, NotPropertyGet, out id, out declared);
                if (other == 0)
                    throw new OfficeError(400, "no_such_member",
                        where + ": " + Documented(info, -1) + " has no member of that name. Run raw describe on the object before it.");
                throw new OfficeError(400, "not_a_property",
                    where + ": " + ((other & ComTypes.INVOKEKIND.INVOKE_FUNC) != 0 ? "it is a method" : "the property cannot be read") +
                    ". raw get reads properties only.");
            }
            // A server may hand arguments the property does not declare to the default member of
            // what it returns, which nothing here has checked.
            if (args.Length > declared)
                throw new OfficeError(400, "bad_request",
                    where + ": the property takes at most " + declared + " arguments, not " + args.Length +
                    ". The default member of what it returns is not applied: name it in a step of its own, such as [\"Item\",1].");
            try
            {
                return Com.Property(target, "[DispID=" + id + "]", args);
            }
            catch (COMException e)
            {
                OfficeError mapped = Com.Map(e);
                if (mapped.Code == "busy") throw;
                throw new OfficeError(mapped.Status, mapped.Code, where + ": " + mapped.Message);
            }
        }

        // How the type information declares `name` when it is used as one of `kinds`, with its member
        // id and the number of arguments it declares: 0 when it declares no such name, or declares it
        // as another kind only. A variable counts as a readable property.
        static ComTypes.INVOKEKIND Bind(ComTypes.ITypeComp names, string name, ComTypes.INVOKEKIND kinds, out int id, out int args)
        {
            ComTypes.ITypeInfo owner;
            ComTypes.DESCKIND found;
            ComTypes.BINDPTR bound;
            id = 0;
            args = 0;
            try
            {
                names.Bind(name, 0, (short)kinds, out owner, out found, out bound);
            }
            catch (COMException e)
            {
                if (e.ErrorCode != TypeETypeMismatch) throw;
                return 0;
            }
            if (found == ComTypes.DESCKIND.DESCKIND_FUNCDESC)
            {
                ComTypes.FUNCDESC f = (ComTypes.FUNCDESC)Marshal.PtrToStructure(bound.lpfuncdesc, typeof(ComTypes.FUNCDESC));
                owner.ReleaseFuncDesc(bound.lpfuncdesc);
                id = f.memid;
                args = f.cParams;
                return f.invkind;
            }
            if (found == ComTypes.DESCKIND.DESCKIND_VARDESC)
            {
                ComTypes.VARDESC v = (ComTypes.VARDESC)Marshal.PtrToStructure(bound.lpvardesc, typeof(ComTypes.VARDESC));
                owner.ReleaseVarDesc(bound.lpvardesc);
                id = v.memid;
                return PropertyGet;
            }
            return 0;
        }

        static bool IsObject(object value)
        {
            return value != null && Marshal.IsComObject(value);
        }

        static OfficeError NoTypeInfo(string where)
        {
            return new OfficeError(409, "no_type_info", where + ": the object before it does not describe its members, so nothing on it can be shown to be a property.");
        }

        static OfficeError NotAnObject(string where)
        {
            return new OfficeError(400, "not_an_object", where + ": the value before it is not an object, so it has no members or elements.");
        }

        static ComTypes.ITypeInfo TypeInfo(object target)
        {
            IDispatchInfo dispatch = target as IDispatchInfo;
            int count;
            ComTypes.ITypeInfo info;
            if (dispatch == null || dispatch.GetTypeInfoCount(out count) != 0 || count == 0 || dispatch.GetTypeInfo(0, 0, out info) != 0) return null;
            return info;
        }

        static string Documented(ComTypes.ITypeInfo info, int memberId)
        {
            string name, doc, helpFile;
            int helpContext;
            info.GetDocumentation(memberId, out name, out doc, out helpContext, out helpFile);
            return name;
        }

        public static string TypeName(object target)
        {
            ComTypes.ITypeInfo info = TypeInfo(target);
            return info == null ? null : Documented(info, -1);
        }

        // Every member of the object's dispatch interface by name, in declaration order. Each one
        // costs two calls to the server, which is seconds for an application object.
        static Dictionary<string, Member> Inspect(object target, string where, out string type)
        {
            if (!IsObject(target)) throw NotAnObject(where);
            ComTypes.ITypeInfo info = TypeInfo(target);
            if (info == null) throw NoTypeInfo(where);
            type = Documented(info, -1);

            IntPtr p;
            info.GetTypeAttr(out p);
            ComTypes.TYPEATTR attr = (ComTypes.TYPEATTR)Marshal.PtrToStructure(p, typeof(ComTypes.TYPEATTR));
            info.ReleaseTypeAttr(p);

            Dictionary<string, Member> members = new Dictionary<string, Member>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < attr.cFuncs; i++)
            {
                info.GetFuncDesc(i, out p);
                ComTypes.FUNCDESC f = (ComTypes.FUNCDESC)Marshal.PtrToStructure(p, typeof(ComTypes.FUNCDESC));
                info.ReleaseFuncDesc(p);
                if ((f.wFuncFlags & FuncFlagRestricted) != 0) continue;

                Member m = Named(members, Documented(info, f.memid));
                if (f.invkind == ComTypes.INVOKEKIND.INVOKE_FUNC)
                {
                    m.Method = true;
                    m.Args = f.cParams;
                }
                else if (f.invkind == ComTypes.INVOKEKIND.INVOKE_PROPERTYGET)
                {
                    m.Readable = true;
                    m.Args = f.cParams;
                }
                else if (!m.Readable)
                {
                    m.Args = f.cParams - 1; // a put takes the new value last
                }
            }
            for (int i = 0; i < attr.cVars; i++)
            {
                info.GetVarDesc(i, out p);
                ComTypes.VARDESC v = (ComTypes.VARDESC)Marshal.PtrToStructure(p, typeof(ComTypes.VARDESC));
                info.ReleaseVarDesc(p);
                Named(members, Documented(info, v.memid)).Readable = true;
            }
            return members;
        }

        static Member Named(Dictionary<string, Member> members, string name)
        {
            Member m;
            if (!members.TryGetValue(name, out m))
            {
                m = new Member();
                m.Name = name;
                members[name] = m;
            }
            return m;
        }
    }
}
