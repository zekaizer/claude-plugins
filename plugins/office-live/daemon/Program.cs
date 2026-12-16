using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;

namespace OfficeLive
{
    delegate object Handler(Request req);

    static class Program
    {
        static readonly TimeSpan IdleLimit = TimeSpan.FromMinutes(15);
        static readonly BlockingCollection<TcpClient> Pending = new BlockingCollection<TcpClient>();
        static readonly Dictionary<string, Handler> Routes = new Dictionary<string, Handler>();
        static bool stopping;

        const int StuckAfterMs = 20000;
        // Stopwatch timestamp taken when the request now being served started, 0 between requests.
        static long servingSince;

        // Runs in a GUI-subsystem process: there is no console, so a startup failure is only visible in daemon.log.
        [STAThread]
        static int Main()
        {
            string dir = AppDomain.CurrentDomain.BaseDirectory;
            try
            {
                Run(dir);
                return 0;
            }
            catch (Exception e)
            {
                File.WriteAllText(Path.Combine(dir, "daemon.log"), DateTime.Now.ToString("o") + " " + e + "\r\n");
                return 1;
            }
        }

        static void Run(string dir)
        {
            bool first;
            using (new Mutex(true, "Local\\office-live-daemon", out first))
            {
                if (!first) return;

                Picture.Init(dir);
                Routes["health"] = Health;
                Routes["shutdown"] = Shutdown;
                Routes["list"] = Listing.List;
                Word.Register(Routes);
                Excel.Register(Routes);
                PowerPoint.Register(Routes);
                Raw.Register(Routes, dir);

                // Port 0: a fixed port can be taken or reserved (WSL mirrored networking reserves host ranges).
                // The token is new on every start, so a stale endpoint file cannot leak a usable one.
                TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
                listener.Start();
                string token = NewToken();
                string endpoint = Path.Combine(dir, "endpoint");
                File.WriteAllText(endpoint, ((IPEndPoint)listener.LocalEndpoint).Port + " " + token + " " + BuildInfo.Version);
                // While the STA thread waits on an Office app that does not answer, nothing it is asked
                // can be served. Callers are told so here instead of queueing until they time out.
                Thread accept = new Thread(delegate()
                {
                    while (true)
                    {
                        TcpClient next = listener.AcceptTcpClient();
                        if (Stuck()) Refuse(next);
                        else Pending.Add(next);
                    }
                });
                accept.IsBackground = true;
                accept.Start();

                MessageFilter.Register();

                // TryTake blocks through the CLR, which pumps COM messages on this STA thread.
                // A raw socket accept here would stall the finalizer thread when it releases Office proxies.
                TcpClient client;
                while (!stopping && Pending.TryTake(out client, IdleLimit))
                {
                    Interlocked.Exchange(ref servingSince, Stopwatch.GetTimestamp());
                    using (client) Serve(client, token);
                    Com.ReleaseAll();
                    Interlocked.Exchange(ref servingSince, 0);
                }
                // The listener is left to process exit: stopping it would throw on the accept thread.
                File.Delete(endpoint);
            }
        }

        static bool Stuck()
        {
            long since = Interlocked.Read(ref servingSince);
            return since != 0 && (Stopwatch.GetTimestamp() - since) * 1000 / Stopwatch.Frequency > StuckAfterMs;
        }

        // Runs on the accept thread.
        static void Refuse(TcpClient client)
        {
            using (client)
            {
                try
                {
                    client.ReceiveTimeout = 5000;
                    client.SendTimeout = 5000;
                    NetworkStream stream = client.GetStream();
                    Request.Read(stream); // closing with the request unread would reset the connection under the response
                    Response.Write(stream, 503, Json.Serialize(Json.Error("not_responding",
                        "An Office application has not answered the previous request for over " + StuckAfterMs / 1000 +
                        " seconds. It may be hung or working on something long. Ask the user to check it, then retry.")));
                }
                catch (IOException)
                {
                    // The client went away.
                }
            }
        }

        static string NewToken()
        {
            byte[] bytes = new byte[32];
            using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }

        static void Serve(TcpClient client, string token)
        {
            client.ReceiveTimeout = 5000;
            client.SendTimeout = 5000;
            NetworkStream stream = client.GetStream();
            Request req;
            try
            {
                req = Request.Read(stream);
            }
            catch (IOException)
            {
                return;
            }

            int status = 200;
            object body;
            try
            {
                if (req.Header("x-office-live-token") != token)
                    throw new OfficeError(401, "unauthorized", "Missing or wrong token.");
                Handler handler;
                if (!Routes.TryGetValue(req.Path, out handler))
                    throw new OfficeError(404, "unknown_endpoint", "No such endpoint: " + req.Path);
                body = handler(req);
                req.RejectUnknown();
            }
            catch (OfficeError e)
            {
                status = e.Status;
                body = Json.Error(e.Code, e.Message);
            }
            catch (COMException e)
            {
                OfficeError mapped = Com.Map(e);
                status = mapped.Status;
                body = Json.Error(mapped.Code, mapped.Message);
            }
            catch (Exception e)
            {
                status = 500;
                body = Json.Error("internal", e.GetType().Name + ": " + e.Message);
            }

            try
            {
                Picture picture = body as Picture;
                if (picture != null) Response.Write(stream, status, "image/png", picture.Png);
                else Response.Write(stream, status, Json.Serialize(body));
            }
            catch (IOException)
            {
                // The client went away; nothing to deliver the response to.
            }
        }

        static object Health(Request req)
        {
            return Json.Obj("version", BuildInfo.Version, "pid", Process.GetCurrentProcess().Id);
        }

        static object Shutdown(Request req)
        {
            if (req.Method != "POST") throw new OfficeError(405, "method_not_allowed", "Use POST.");
            stopping = true;
            return Json.Obj("stopping", true);
        }
    }
}
