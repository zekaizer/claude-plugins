using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace OfficeLive
{
    // What Word, Excel and PowerPoint share: an application object with a collection of open
    // documents, an active one, and a collection of Protected View windows.
    sealed class OfficeApp
    {
        public readonly string Key;
        readonly string progId;
        readonly string name;
        readonly string collection;
        readonly string activeMember;

        public OfficeApp(string key, string progId, string name, string collection, string activeMember)
        {
            Key = key;
            this.progId = progId;
            this.name = name;
            this.collection = collection;
            this.activeMember = activeMember;
        }

        public object Attach()
        {
            return Com.Attach(progId, name);
        }

        // The document named by `doc` (file name or full path), or the active one.
        public object Open(object app, Request req)
        {
            string want = req.Get("doc");
            if (want == null) return Active(app);
            foreach (object d in Com.Each(Com.Get(app, collection)))
                if (Same(want, Com.Str(d, "Name")) || Same(want, Com.Str(d, "FullName"))) return d;
            foreach (object w in Com.Each(Com.Get(app, "ProtectedViewWindows")))
                if (Same(want, Com.Str(w, "SourceName")) || Same(want, SourceFile(w))) throw ProtectedView();
            throw new OfficeError(409, "document_not_found", name + " has no open document named " + want + ".");
        }

        // The document the user is looking at. Fails when that is a Protected View window,
        // even if other documents are open behind it.
        public object Active(object app)
        {
            object active = ActiveOrNull(app);
            if (active != null) return active;
            if (Com.Int(app, "ProtectedViewWindows", "Count") > 0) throw ProtectedView();
            throw new OfficeError(409, "no_document", name + " has no open document.");
        }

        object ActiveOrNull(object app)
        {
            if (Com.Int(app, collection, "Count") == 0) return null;
            try
            {
                // Excel returns nothing here when only hidden workbooks are open.
                return Com.Get(app, activeMember);
            }
            catch (COMException)
            {
                // Word and PowerPoint fail the call while a Protected View window has the focus.
                if (Com.Int(app, "ProtectedViewWindows", "Count") > 0) return null;
                throw;
            }
        }

        static string SourceFile(object protectedViewWindow)
        {
            return System.IO.Path.Combine(Com.Str(protectedViewWindow, "SourcePath"), Com.Str(protectedViewWindow, "SourceName"));
        }

        public List<object> Documents()
        {
            object app = Attach();
            List<object> docs = new List<object>();
            string active = Com.Str(ActiveOrNull(app), "FullName");
            foreach (object d in Com.Each(Com.Get(app, collection)))
            {
                string fullName = Com.Str(d, "FullName");
                // `path` is null for a document that has never been saved.
                docs.Add(Json.Obj("name", Com.Str(d, "Name"), "path", Com.Str(d, "Path").Length == 0 ? null : fullName,
                                  "saved", Com.Bool(d, "Saved"), "active", fullName == active, "protected_view", false));
            }
            foreach (object w in Com.Each(Com.Get(app, "ProtectedViewWindows")))
                docs.Add(Json.Obj("name", Com.Str(w, "SourceName"), "path", SourceFile(w), "saved", true, "active", false, "protected_view", true));
            return docs;
        }

        public static bool Same(string a, string b)
        {
            return string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        }

        OfficeError ProtectedView()
        {
            return new OfficeError(409, "protected_view", "The document is open in Protected View. Ask the user to click Enable Editing.");
        }
    }

    static class Listing
    {
        public static object List(Request req)
        {
            List<object> apps = new List<object>();
            foreach (OfficeApp app in new[] { Word.App, Excel.App, PowerPoint.App }) apps.Add(Describe(app));
            return Json.Obj("apps", apps);
        }

        // One busy or absent application must not hide the documents of the others.
        static object Describe(OfficeApp app)
        {
            try
            {
                return Json.Obj("app", app.Key, "running", true, "documents", app.Documents());
            }
            catch (OfficeError e)
            {
                if (e.Code != "app_not_running") throw;
                return Json.Obj("app", app.Key, "running", false, "documents", new List<object>());
            }
            catch (COMException e)
            {
                return Json.Obj("app", app.Key, "running", true, "error", Com.Map(e).Code);
            }
        }
    }
}
