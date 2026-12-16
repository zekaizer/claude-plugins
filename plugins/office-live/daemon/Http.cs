using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Web.Script.Serialization;

namespace OfficeLive
{
    // HttpListener is avoided: http.sys matches the Host header against reserved prefixes and
    // needs a URL ACL for anything but "localhost", which breaks callers that use 127.0.0.1.
    sealed class Request
    {
        const int MaxHead = 16 * 1024;

        public string Method;
        public string Path;
        readonly Dictionary<string, string> query = new Dictionary<string, string>();
        readonly Dictionary<string, string> headers = new Dictionary<string, string>();
        readonly HashSet<string> asked = new HashSet<string>();

        public static Request Read(NetworkStream stream)
        {
            byte[] buf = new byte[MaxHead];
            int len = 0;
            int end = -1;
            while (end < 0)
            {
                if (len == buf.Length) throw new IOException("request head too large");
                int n = stream.Read(buf, len, buf.Length - len);
                if (n == 0) throw new IOException("connection closed before the request head ended");
                len += n;
                end = Encoding.ASCII.GetString(buf, 0, len).IndexOf("\r\n\r\n", StringComparison.Ordinal);
            }

            string[] lines = Encoding.ASCII.GetString(buf, 0, end).Split(new[] { "\r\n" }, StringSplitOptions.None);
            string[] start = lines[0].Split(' ');
            if (start.Length < 2) throw new IOException("malformed request line");

            Request req = new Request();
            req.Method = start[0];
            string target = start[1];
            int q = target.IndexOf('?');
            req.Path = (q < 0 ? target : target.Substring(0, q)).Trim('/');
            if (q >= 0)
            {
                foreach (string pair in target.Substring(q + 1).Split('&'))
                {
                    if (pair.Length == 0) continue;
                    int eq = pair.IndexOf('=');
                    string key = eq < 0 ? pair : pair.Substring(0, eq);
                    string value = eq < 0 ? "" : pair.Substring(eq + 1);
                    req.query[Decode(key)] = Decode(value);
                }
            }
            for (int i = 1; i < lines.Length; i++)
            {
                int colon = lines[i].IndexOf(':');
                if (colon > 0) req.headers[lines[i].Substring(0, colon).Trim().ToLowerInvariant()] = lines[i].Substring(colon + 1).Trim();
            }
            return req;
        }

        static string Decode(string s)
        {
            return Uri.UnescapeDataString(s.Replace('+', ' '));
        }

        public string Header(string name)
        {
            string value;
            return headers.TryGetValue(name, out value) ? value : null;
        }

        public string Get(string name)
        {
            asked.Add(name);
            string value;
            return query.TryGetValue(name, out value) && value.Length > 0 ? value : null;
        }

        // Call after the handler: a parameter it never asked for is a misspelt or misplaced one,
        // and ignoring it would answer a different question than the caller put.
        public void RejectUnknown()
        {
            foreach (string name in query.Keys)
                if (!asked.Contains(name)) throw new OfficeError(400, "bad_request", "Unknown parameter for " + Path + ": " + name + ".");
        }

        // For an endpoint that changes something: a GET can be repeated by anything on the way.
        public void NeedPost()
        {
            if (Method != "POST") throw new OfficeError(405, "method_not_allowed", "Use POST.");
        }

        public string Need(string name)
        {
            string value = Get(name);
            if (value == null) throw new OfficeError(400, "bad_request", name + " is required.");
            return value;
        }

        public bool Flag(string name)
        {
            string value = Get(name);
            return value == "1" || value == "true";
        }

        public int Int(string name, int fallback, int min, int max)
        {
            string value = Get(name);
            if (value == null) return fallback;
            int n;
            if (!int.TryParse(value, out n) || n < min || n > max)
                throw new OfficeError(400, "bad_request", name + " must be an integer between " + min + " and " + max + ".");
            return n;
        }
    }

    static class Response
    {
        public static void Write(NetworkStream stream, int status, string json)
        {
            Write(stream, status, "application/json; charset=utf-8", Encoding.UTF8.GetBytes(json));
        }

        public static void Write(NetworkStream stream, int status, string contentType, byte[] body)
        {
            string head = "HTTP/1.1 " + status + " " + (status == 200 ? "OK" : "Error") + "\r\n" +
                          "Content-Type: " + contentType + "\r\n" +
                          "Content-Length: " + body.Length + "\r\n" +
                          "Connection: close\r\n\r\n";
            byte[] headBytes = Encoding.ASCII.GetBytes(head);
            stream.Write(headBytes, 0, headBytes.Length);
            stream.Write(body, 0, body.Length);
        }
    }

    static class Json
    {
        public static Dictionary<string, object> Obj(params object[] pairs)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            for (int i = 0; i < pairs.Length; i += 2) d[(string)pairs[i]] = pairs[i + 1];
            return d;
        }

        public static object Error(string code, string message)
        {
            return Obj("error", Obj("code", code, "message", message));
        }

        public static string Serialize(object value)
        {
            JavaScriptSerializer s = new JavaScriptSerializer();
            s.MaxJsonLength = int.MaxValue;
            return s.Serialize(value);
        }
    }

    static class Limit
    {
        public const int Items = 500;
        public const int Snippet = 200;

        public static string Chars(string s, int max)
        {
            return s.Length > max ? s.Substring(0, max) : s;
        }
    }

    sealed class OfficeError : Exception
    {
        public readonly int Status;
        public readonly string Code;

        public OfficeError(int status, string code, string message) : base(message)
        {
            Status = status;
            Code = code;
        }
    }
}
