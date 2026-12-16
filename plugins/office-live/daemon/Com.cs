using System;
using System.Collections;
using System.Reflection;
using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;

namespace OfficeLive
{
    [ComImport, Guid("00000016-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IOleMessageFilter
    {
        [PreserveSig] int HandleInComingCall(int callType, IntPtr caller, int tickCount, IntPtr interfaceInfo);
        [PreserveSig] int RetryRejectedCall(IntPtr callee, int tickCount, int rejectType);
        [PreserveSig] int MessagePending(IntPtr callee, int tickCount, int pendingType);
    }

    // Must be registered on the STA thread that makes the Office calls.
    sealed class MessageFilter : IOleMessageFilter
    {
        const int RetryLimitMs = 5000;
        const int ServerCallRetryLater = 2;

        [DllImport("ole32.dll")]
        static extern int CoRegisterMessageFilter(IOleMessageFilter newFilter, out IOleMessageFilter oldFilter);

        public static void Register()
        {
            IOleMessageFilter old;
            Marshal.ThrowExceptionForHR(CoRegisterMessageFilter(new MessageFilter(), out old));
        }

        public int HandleInComingCall(int callType, IntPtr caller, int tickCount, IntPtr interfaceInfo)
        {
            return 0; // SERVERCALL_ISHANDLED
        }

        // Returns the delay before the next attempt in ms, or -1 to fail the call with RPC_E_CALL_REJECTED.
        public int RetryRejectedCall(IntPtr callee, int tickCount, int rejectType)
        {
            return rejectType == ServerCallRetryLater && tickCount < RetryLimitMs ? 100 : -1;
        }

        public int MessagePending(IntPtr callee, int tickCount, int pendingType)
        {
            return 2; // PENDINGMSG_WAITDEFPROCESS
        }
    }

    static class Com
    {
        const int MkEUnavailable = unchecked((int)0x800401E3);
        const int CoEClassString = unchecked((int)0x800401F3);
        const int RpcECallRejected = unchecked((int)0x80010001);
        const int RpcEServerCallRetryLater = unchecked((int)0x8001010A);
        const int VbaEIgnore = unchecked((int)0x800AC472); // Excel while a cell is being edited

        // Attaches to a running instance only; never starts the application.
        public static object Attach(string progId, string name)
        {
            try
            {
                return Marshal.GetActiveObject(progId);
            }
            catch (COMException e)
            {
                if (e.ErrorCode == MkEUnavailable || e.ErrorCode == CoEClassString)
                    throw new OfficeError(409, "app_not_running", name + " is not running in this desktop session.");
                throw;
            }
        }

        // Late-bound call through IDispatch. C# `dynamic` is not used - its COM binder loads the Office
        // type library on the first use of every interface, measured at 5 to 12 s each.
        public static object Get(object target, string member, params object[] args)
        {
            return Invoke(BindingFlags.GetProperty | BindingFlags.InvokeMethod, target, member, args);
        }

        // Sends DISPATCH_PROPERTYGET alone: a server that honours the invoke kind refuses to run a method.
        public static object Property(object target, string member, params object[] args)
        {
            return Invoke(BindingFlags.GetProperty, target, member, args);
        }

        // The value to assign goes last, after the property's own arguments.
        public static void Set(object target, string member, params object[] args)
        {
            Invoke(BindingFlags.SetProperty, target, member, args);
        }

        static object Invoke(BindingFlags kind, object target, string member, object[] args)
        {
            try
            {
                return target.GetType().InvokeMember(member, kind, null, target, args);
            }
            catch (TargetInvocationException e)
            {
                ExceptionDispatchInfo.Capture(e.InnerException).Throw();
                throw;
            }
        }

        // Follows argument-less members in order; null as soon as one of them returns nothing.
        public static object Walk(object target, params string[] path)
        {
            foreach (string member in path)
            {
                if (target == null) return null;
                target = Get(target, member);
            }
            return target;
        }

        public static string Str(object target, params string[] path)
        {
            return (string)Walk(target, path);
        }

        public static int Int(object target, params string[] path)
        {
            return Convert.ToInt32(Walk(target, path));
        }

        // True for VARIANT_TRUE and for MsoTriState.msoTrue (-1).
        public static bool Bool(object target, params string[] path)
        {
            return Convert.ToInt32(Walk(target, path)) != 0;
        }

        public static IEnumerable Each(object collection)
        {
            return (IEnumerable)collection;
        }

        public static OfficeError Map(COMException e)
        {
            if (e.ErrorCode == RpcECallRejected || e.ErrorCode == RpcEServerCallRetryLater || e.ErrorCode == VbaEIgnore)
                return new OfficeError(503, "busy", "The application is busy (a dialog is open or a cell is being edited). Ask the user to finish, then retry.");
            return new OfficeError(500, "com_error", "0x" + e.ErrorCode.ToString("X8") + " " + e.Message);
        }

        // Office stays alive after the user closes it for as long as a proxy to it exists,
        // so every request drops all of them before the next one is taken.
        public static void ReleaseAll()
        {
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
            GC.WaitForPendingFinalizers();
        }
    }
}
