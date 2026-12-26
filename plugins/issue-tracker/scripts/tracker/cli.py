"""Command line: run, issues, edit, doctor, install, timer, probe."""
import argparse
import difflib
import fcntl
import getpass
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import __version__, config
from .agent import AgentError, Claude
from .notes import Note
from .run import EditError, Runner
from .state import State
from .vault import AgentVault, DirVault, VaultError

PKG = Path(__file__).parent
UNIT = "issue-tracker"
EXIT_REFUSED = 3  # a patch was refused; 2 stays for config errors
EXIT_UNREAD = 69  # a full run read no message; its note is written, and systemd starts it again
_UNDONE = "not completed: "  # doctor finds these lines in the log
# What a model or a proxy in front of it is reached with.
_MODEL_ENV = re.compile(r"ANTHROPIC_\w+|CLAUDE_CODE_(USE|CLIENT)_\w+|CLAUDE_CODE_OAUTH_TOKEN|CLAUDE_CONFIG_DIR|(HTTPS?|ALL|NO)_PROXY|NODE_EXTRA_CA_CERTS|SSL_CERT_FILE", re.I)
_DAYS = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}


def vault_dir(cfg):
    """The user's vault folder. Raises ValueError when it is not there - one made in its place would swallow the notes."""
    root = Path(cfg["vault"]["path"]).expanduser()
    if not root.is_absolute():
        raise ValueError(f"vault.path must start with / or ~: {root}")
    if not root.is_dir():
        raise ValueError(f"vault.path is not a folder: {root}")
    return root


def config_error(home, e):
    print(f"config: {e}\nrun /issue-tracker:setup or fix {home / 'config.toml'}", file=sys.stderr)
    return 2


def make_vault(cfg, home, claude):
    """Raises ValueError when the configured vault folder is not there."""
    v = cfg["vault"]
    if v["mode"] == "dir":
        return DirVault(vault_dir(cfg) / v["tracker_dir"])
    guide = home / v["guide"]
    return AgentVault(claude, cfg, guide.read_text(encoding="utf-8") if guide.is_file() else "")


def log_file(home, now):
    return home / "log" / f"{now:%Y-%m-%d}.log"


def make_logger(home, now):
    (home / "log").mkdir(exist_ok=True)
    for old in sorted((home / "log").glob("*.log"))[:-14] + sorted((home / "log").glob("*.calls.jsonl"))[:-14]:
        old.unlink()
    path = log_file(home, now)

    def log(msg):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%H:%M:%S} {msg}\n")
    return log


def with_runner(home, a, dry_run, body, lock=True, start=""):
    """Load the config, take the run lock, log the start, build a Runner and call body(runner, now). Returns the exit code."""
    try:
        cfg = config.load(home / "config.toml")
    except (OSError, ValueError) as e:
        return config_error(home, e)
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.fromisoformat(a.now) if a.now else datetime.now(tz)
    now = (now if now.tzinfo else now.replace(tzinfo=tz)).astimezone(tz).replace(microsecond=0)
    log = make_logger(home, now)
    with open(home / "lock", "w") as held:
        if lock:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("another run is in progress", file=sys.stderr)
                return 75
        if getattr(a, "scheduled", False) and log_file(home, now).is_file() and served(cfg, now) in log_file(home, now).read_text(encoding="utf-8"):
            print(served(cfg, now))
            return 0
        if start:
            log(start)
        claude = Claude(cfg, home, log, home / "log" / f"{now:%Y-%m-%d}.calls.jsonl")
        try:
            vault = make_vault(cfg, home, claude)
        except ValueError as e:
            log(f"{a.cmd} failed: {e}")
            return config_error(home, e)
        try:
            return body(Runner(cfg, home, vault, claude, State(home / "state.json"), now, log, dry_run), now)
        except VaultError as e:
            log(f"{a.cmd} failed: {e}")
            print(f"vault error: {e}", file=sys.stderr)
            return 1
        except EditError as e:
            print(f"refused: {e}", file=sys.stderr)
            return EXIT_REFUSED
        except Exception:
            log(f"{a.cmd} crashed:\n{traceback.format_exc()}")
            raise


def report_run(runner, now):
    print(f"wrote {len(runner.plan)} notes; daily note: Daily/{now.date().isoformat()}.md")
    for o in runner.ops:
        print(f"  ! {o}")


def cmd_run(home, a):
    def body(runner, now):
        runner.run(refresh=a.refresh)
        for detail in runner.undone:
            runner.log(f"{_UNDONE}{detail}")
        runner.log(f"run done: {len(runner.plan)} notes written, {len(runner.ops)} notes in ops")
        if a.dry_run:
            print(json.dumps({"would_write": runner.plan, "ops": runner.ops}, ensure_ascii=False, indent=1))
        else:
            report_run(runner, now)
        if a.refresh is None and runner.read_nothing():
            return EXIT_UNREAD
        if a.scheduled and not a.dry_run:
            runner.log(served(runner.cfg, now))
        return 0
    return with_runner(home, a, a.dry_run, body, start=f"run start refresh={a.refresh} dry_run={a.dry_run}{' scheduled' if a.scheduled else ''}")


def cmd_issues(home, a):
    def body(runner, _now):
        print(json.dumps(runner.describe(a.issue), ensure_ascii=False, indent=1))
        return 0
    return with_runner(home, a, True, body, lock=False)


def print_diff(path, before, after):
    print("\n".join(difflib.unified_diff(before.split("\n"), after.split("\n"), path, path, lineterm="")))


def cmd_edit(home, a):
    """Apply a JSON patch from stdin to one issue, print what it changed and retrack; --dry-run only prints."""
    try:
        patch = json.loads(sys.stdin.read())
    except json.JSONDecodeError as e:
        print(f"refused: the patch is not JSON ({e})", file=sys.stderr)
        return EXIT_REFUSED

    def body(runner, now):
        if a.dry_run:
            print_diff(*runner.preview_edit(a.issue, patch))
            return 0
        runner.run(refresh=[a.issue], edit=(a.issue, patch))
        runner.log(f"edit done: {len(runner.plan)} notes written")
        print_diff(*runner.edited)
        print()
        report_run(runner, now)
        issue = runner.issues[a.issue]
        saved = Note(issue.original)
        print(f"\n{issue.path} - {saved.get('status')}\n{saved.section(runner.L['state']).strip()}")
        if saved.get("status") != "active":
            print(f"not re-tracked while {saved.get('status')}")
        if issue.note.render() != issue.original:
            print("the edit was written, but the re-tracked state could not be saved; the next run retries", file=sys.stderr)
            return 1
        return 0
    return with_runner(home, a, a.dry_run, body, start="" if a.dry_run else f"edit start {a.issue}")


def cmd_install(home, a):
    """Copy the runner next to its data so the timer keeps a stable path across plugin updates."""
    home.mkdir(parents=True, exist_ok=True)
    src = PKG.parent
    if src.resolve() != home.resolve():
        home.chmod(0o700)  # tokens in config.toml, message contents in state.json and log/
        shutil.copytree(PKG, home / "tracker", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(src / "issue_tracker.py", home / "issue_tracker.py")
    (home / "guides" / "providers").mkdir(parents=True, exist_ok=True)
    if not (home / "config.toml").exists():
        shutil.copy2(PKG / "templates" / "config.toml", home / "config.toml")
        print(f"created {home / 'config.toml'} - edit it, then run doctor")
    print(f"installed runner {__version__} in {home}")
    return 0


def unit_files(home, cfg):
    """systemd units. PATH is captured now - a user service does not see the login shell's PATH, where claude lives.

    The start limit is what ends the restarts. Its interval outlasts four slow runs and is over before the next morning.
    """
    days = ",".join(_DAYS[d] for d in cfg["schedule"]["days"])
    service = (
        f"[Unit]\nDescription=Issue tracker daily run\nStartLimitBurst={config.RETRIES + 1}\nStartLimitIntervalSec=43200\n\n"
        f"[Service]\nType=oneshot\nRestart=on-failure\nRestartSec={config.RETRY_MIN * 60}\n"
        f'Environment="PATH={os.environ.get("PATH", "")}"\n'
        f"ExecStart={sys.executable} {home / 'issue_tracker.py'} --home {home} run --scheduled\n"
    )
    timer = (
        "[Unit]\nDescription=Issue tracker daily run\n\n[Timer]\n"
        f"OnCalendar={days} *-*-* {cfg['schedule']['time']}:00 {cfg['timezone']}\n"
        "Persistent=true\n\n[Install]\nWantedBy=timers.target\n"
    )
    return {f"{UNIT}.service": service, f"{UNIT}.timer": timer}


def on_wsl():
    return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()


def _windows(exe, *args):
    """Run a Windows program from WSL2. None when none can be started here."""
    try:
        return subprocess.run([exe, *args], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None


def task_command(home):
    return f"{home / 'issue_tracker.py'} --home {home} timer run"


def task_script(home, cfg):
    """PowerShell that registers the Windows task. No double quotes in it: they do not survive the way into Windows."""
    names = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    days = ",".join(name for key, name in zip(config.DAYS, names) if key in (cfg["schedule"]["days"] or config.DAYS))
    at = datetime.strptime(cfg["schedule"]["time"], "%H:%M").strftime("%H:%M")
    distro = f"-d {os.environ['WSL_DISTRO_NAME']} " if os.environ.get("WSL_DISTRO_NAME") else ""
    # A start boundary without an offset follows the clock of Windows; the one -At makes carries the offset of today.
    return "; ".join((
        "$ErrorActionPreference = 'Stop'", "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
        f"$a = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument '--headless wsl.exe {distro}-u {getpass.getuser()} -- {sys.executable} {task_command(home)}'",
        f"$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At {at}", f"$t.StartBoundary = '2026-01-01T{at}:00'",
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)",
        f"Register-ScheduledTask -TaskName '{UNIT}' -Action $a -Trigger $t -Settings $s -Force | Out-Null"))


def task_problem(home, cfg, xml):
    """Why the registered Windows task does not start the scheduled run when config.toml asks for it, or ""."""
    xml = html.unescape(xml.replace("\0", ""))  # UTF-16 read as UTF-8 differs from it by the zeros
    at = datetime.strptime(cfg["schedule"]["time"], "%H:%M").strftime("%H:%M")
    if task_command(home) not in xml:
        return "starts something else"
    if re.search(r"<Settings>.*<Enabled>false</Enabled>", xml, re.S):
        return "is switched off"
    days = {d[:3].lower() for d in re.findall(r"<(\w+day) ?/>", xml)}
    found = re.search(r"<StartBoundary>[^<T]*T(\d\d:\d\d)", xml)
    if not found or found[1] != at or days != set(cfg["schedule"]["days"] or config.DAYS):
        return "has other days or another time than [schedule]"
    return ""


def _systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def shell_only(cfg):
    """A hint naming the variables this shell reaches the model with and the service does not get, or "". Never their values."""
    given = {line.split("=", 1)[0] for line in _systemctl("show-environment").stdout.splitlines()} | set(cfg["claude"]["env"])
    # The desktop app sets this one to the public address in every session.
    names = sorted(n for n, v in os.environ.items() if _MODEL_ENV.fullmatch(n) and n not in given and v != "https://api.anthropic.com")
    if not names:
        return ""
    return (f"a scheduled run does not get {', '.join(names)} from this shell: put what the model needs into [claude.env] of config.toml, "
            "unless Claude Code's settings.json sets it")


def unit_dir():
    return Path.home() / ".config" / "systemd" / "user"


def cmd_timer(home, a):
    if a.action == "status":
        r = _systemctl("list-timers", f"{UNIT}.timer", "--no-pager")
        print(r.stdout.strip() or r.stderr.strip())
        return r.returncode
    if a.action == "remove":
        _systemctl("disable", "--now", f"{UNIT}.timer")
        _systemctl("stop", f"{UNIT}.service")  # one that failed would start again without the timer
        for name in (f"{UNIT}.service", f"{UNIT}.timer"):
            (unit_dir() / name).unlink(missing_ok=True)
        _systemctl("daemon-reload")
        print("timer removed")
        if on_wsl():
            task = _windows("schtasks.exe", "/query", "/tn", UNIT)
            if task and task.returncode == 0:
                task = _windows("schtasks.exe", "/delete", "/tn", UNIT, "/f")
                left = not task or task.returncode
            else:
                left = not task
            print(f"the Windows task could not be removed: delete {UNIT} in Task Scheduler if it is there" if left else "no Windows task left")
        return 0
    if a.action == "run":
        # WSL stops soon after the last command from Windows ends, so this one lasts until the repeats of a failed run are over.
        _systemctl("start", f"{UNIT}.service")
        while (state := _systemctl("show", "-p", "ActiveState", "--value", f"{UNIT}.service").stdout.strip()) == "activating":
            time.sleep(20)
        return 1 if state == "failed" else 0
    if a.action == "windows" and not on_wsl():
        print("a Windows task is only for WSL2; here the systemd timer is enough", file=sys.stderr)
        return 2
    try:
        cfg = config.load(home / "config.toml")
    except (OSError, ValueError) as e:
        return config_error(home, e)
    if a.action == "windows":
        r = _windows("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", task_script(home, cfg))
        if not r or r.returncode:
            print(f"could not register the Windows task: {r.stderr.strip() if r else 'Windows programs do not start from this shell'}", file=sys.stderr)
            return 1
        print(f"Windows task {UNIT} registered")
        return 0
    unit_dir().mkdir(parents=True, exist_ok=True)
    for name, text in unit_files(home, cfg).items():
        (unit_dir() / name).write_text(text)
    _systemctl("daemon-reload")
    _systemctl("reset-failed", f"{UNIT}.service")  # the start limit counts anew, so a run can be tried right after a fix
    r = _systemctl("enable", "--now", f"{UNIT}.timer")
    if r.returncode:
        print(f"could not enable the timer: {r.stderr.strip()}", file=sys.stderr)
        return 1
    print(_systemctl("list-timers", f"{UNIT}.timer", "--no-pager").stdout.strip())
    if hint := shell_only(cfg):
        print(f"note: {hint}")
    return 0


def cmd_probe(home, a):
    """Exercise the vault or one provider with the exact flags a real run uses."""
    try:
        cfg = config.load(home / "config.toml")
    except (OSError, ValueError) as e:
        return config_error(home, e)
    now = datetime.now(ZoneInfo(cfg["timezone"])).replace(microsecond=0)
    claude = Claude(cfg, home, lambda m: None)
    try:
        if a.target == "vault":
            try:
                vault = make_vault(cfg, home, claude)
            except ValueError as e:
                return config_error(home, e)
            path = "Daily/.probe.md"
            text = f"---\nprobe: {now.isoformat()}\n---\nissue-tracker probe 한글 ✓\n"
            vault.write(path, text)
            ok = vault.read([path]).get(path, "").strip() == text.strip() and path in vault.list()
            if isinstance(vault, DirVault):
                (vault.root / path).unlink()
            print("vault: ok (wrote, listed and read back a probe note)" if ok
                  else "vault: FAILED, the note read back differs from what was written")
            return 0 if ok else 1
        runner = Runner(cfg, home, None, claude, State(home / "state.json"), now, lambda m: None, dry_run=True)
        if a.target not in runner.providers:
            print(f"no provider named {a.target!r} in config.toml", file=sys.stderr)
            return 2
        runner.providers = {a.target: runner.providers[a.target]}
        runner.check_providers()
        if a.target in runner.fresh:
            print(f"{a.target}: ok, data fresh until {runner.fresh[a.target]:%Y-%m-%d %H:%M}")
        for o in runner.ops:
            print(f"  ! {o}")
        if claude.denied:
            print(f"  ! denied tools: {', '.join(claude.denied)}")
        return 0 if a.target in runner.fresh else 1
    except (AgentError, VaultError) as e:
        print(f"{a.target}: FAILED, {e}", file=sys.stderr)
        return 1


def last_run(home):
    """(day, log file, its lines) of the newest full run, from its start to the next command's, or None. A refresh, an edit and a dry run are none."""
    for path in sorted((home / "log").glob("*.log"), reverse=True):
        runs = re.split(r"(?m)^(?=\S+ (?:run|edit) start )", path.read_text(encoding="utf-8"))
        full = [r.strip().splitlines() for r in runs if re.search(r" run start refresh=None dry_run=False( scheduled)?$", r.split("\n", 1)[0])]
        if full:
            return path.stem, path, full[-1]
    return None


def last_due(cfg, now):
    """The newest day on which the timer should have started a run by now."""
    at = datetime.strptime(cfg["schedule"]["time"], "%H:%M").time()
    days = cfg["schedule"]["days"] or config.DAYS
    past = (now.date() - timedelta(days=n) for n in range(0 if now.time() >= at else 1, 9))
    return next(d.isoformat() for d in past if config.DAYS[d.weekday()] in days)


def served(cfg, now):
    """What a scheduled run that read the messages logs. The next scheduled start of that day finds it and does nothing.

    It names the day the run was due: one made up for at night does not stand for the run of the morning.
    """
    return f"the scheduled run due on {last_due(cfg, now)} is done"


def run_in_progress(home):
    try:
        with open(home / "lock") as held:
            fcntl.flock(held, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def cmd_doctor(home, a):
    """One line per check, problem first with what to do about it."""
    bad = 0

    def report(ok, text, fix=""):
        nonlocal bad
        bad += not ok
        print(("ok   " if ok else "FAIL ") + text + (f"\n     -> {fix}" if fix and not ok else ""))

    report(sys.version_info >= (3, 11), f"python {sys.version.split()[0]}", "Python 3.11 or newer is required")
    try:
        cfg = config.load(home / "config.toml")
        report(True, f"config {home / 'config.toml'}")
    except (OSError, ValueError) as e:
        report(False, f"config: {e}", f"fix {home / 'config.toml'} or run /issue-tracker:setup")
        return 1
    installed_units = {name: (unit_dir() / name).read_text() if (unit_dir() / name).is_file() else "" for name in unit_files(home, cfg)}
    path = re.search(r'(?m)^Environment="PATH=(.*)"$', installed_units[f"{UNIT}.service"])
    report(bool(shutil.which(cfg["claude"]["bin"], path=path and path[1])), f"claude CLI ({cfg['claude']['bin']})",
           "install Claude Code or set claude.bin; if it moved since the timer was installed, run: issue_tracker.py timer install")
    report((home / "tracker" / "__init__.py").exists(), "runner installed in the data directory", "run /issue-tracker:setup")
    installed = home / "tracker" / "__init__.py"
    if installed.exists() and PKG.resolve() != (home / "tracker").resolve():
        same = installed.read_text() == (PKG / "__init__.py").read_text()
        report(same, "installed runner matches the plugin version", "run /issue-tracker:setup to update the runner")
    if cfg["vault"]["mode"] == "dir":
        try:
            report(True, f"vault directory {vault_dir(cfg)}")
        except ValueError as e:
            report(False, str(e), "set vault.path to your vault folder, or make the folder available")
    else:
        report((home / cfg["vault"]["guide"]).is_file(), f"vault guide {cfg['vault']['guide']}", "write the guide or rerun setup")
    report(bool(cfg["providers"]), f"{len(cfg['providers'])} provider(s) configured", "add a [[providers]] entry or rerun setup")
    for p in cfg["providers"]:
        report((home / p["guide"]).is_file(), f"provider {p['name']}: guide {p['guide']}", "write the guide or rerun setup")
        report(bool(p["self_ids"]), f"provider {p['name']}: your accounts there (self_ids)",
               "set self_ids to your address or account and your name as others write it; without them the tracker cannot tell what is asked of you")
    r = _systemctl("is-enabled", f"{UNIT}.timer")
    enabled = r.stdout.strip() == "enabled"
    report(enabled, "systemd timer enabled", "run: issue_tracker.py timer install")
    if enabled:
        # PATH and the interpreter are those of the shell that installed the units, not something the config asks for.
        shell = re.compile(r"(?m)^Environment=.*\n|(?<=^ExecStart=)\S+")
        report(all(shell.sub("", installed_units[name]) == shell.sub("", text) for name, text in unit_files(home, cfg).items()),
               "systemd units as config.toml and this version ask for", "run: issue_tracker.py timer install")
    if on_wsl():
        task = _windows("schtasks.exe", "/query", "/tn", UNIT, "/xml")
        if task:
            problem = task_problem(home, cfg, task.stdout) if task.returncode == 0 else "does not exist"
            report(not problem, f"Windows task that starts the scheduled run{' ' + problem if problem else ''}",
                   "run: issue_tracker.py timer windows. Without it the run waits until you open WSL")
        else:
            print("?    Windows task that starts the scheduled run could not be checked: Windows programs do not start from this shell")
    if run_in_progress(home):
        print("ok   a run is in progress")
        return 1 if bad else 0
    tz = ZoneInfo(cfg["timezone"])
    due, last = last_due(cfg, datetime.fromisoformat(a.now) if a.now else datetime.now(tz)), last_run(home)
    if not last or last[0] < due:
        report(False, f"no run since {last[0]}, though one was due on {due}" if last else "no run yet",
               ("Windows was off or nobody was logged in to it, " if on_wsl() else
                "the machine was off, or you were not logged in (`loginctl enable-linger` lets the timer run without a login), ") + "or the run died at once: "
               f"see journalctl --user -u {UNIT}. To make the note now, run: issue_tracker.py run")
        return 1
    day, log, lines = last
    undone = [l.split(_UNDONE, 1)[1] for l in lines if _UNDONE in l]
    again = "; when it is fixed, make the note again with: issue_tracker.py run"
    hint = f"\n     -> {names}" if (names := shell_only(cfg)) else ""
    if not any(" run done: " in l for l in lines):
        report(False, f"last run {day} did not finish: {lines[-1]}", f"see the end of {log} and journalctl --user -u {UNIT}{again}{hint}")
    else:
        report(not undone, f"last run {day}" + "".join(f"\n       {u}" for u in undone), f"see {log}, and try a source with: issue_tracker.py probe <provider>{again}{hint}")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="issue_tracker.py")
    ap.add_argument("--home", type=Path, default=PKG.parent, help="data directory (config.toml, state.json, guides/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="daily run")
    run.add_argument("--dry-run", action="store_true", help="call the agents but write nothing")
    run.add_argument("--refresh", nargs="*", metavar="ISSUE_ID", default=None,
                     help="quick pass: apply your edits and track the given issues; no discovery or summary")
    run.add_argument("--scheduled", action="store_true", help="what the timer starts: does nothing after a scheduled run of the same day that could read the messages")
    run.add_argument("--now", help=argparse.SUPPRESS)
    issues = sub.add_parser("issues", help="list issues as JSON, or show one")
    issues.add_argument("issue", nargs="?", metavar="ISSUE_ID")
    issues.add_argument("--now", help=argparse.SUPPRESS)
    edit = sub.add_parser("edit", help="apply a JSON patch from stdin to one issue and retrack it")
    edit.add_argument("issue", metavar="ISSUE_ID")
    edit.add_argument("--dry-run", action="store_true", help="print the diff, write nothing")
    edit.add_argument("--now", help=argparse.SUPPRESS)
    sub.add_parser("install", help="copy the runner into --home")
    timer = sub.add_parser("timer", help="manage the systemd user timer, and on WSL2 the Windows task that starts the scheduled run")
    timer.add_argument("action", choices=["install", "windows", "remove", "status", "run"])
    probe = sub.add_parser("probe", help="test the vault or a provider with real run flags")
    probe.add_argument("target", help='"vault" or a provider name')
    doctor = sub.add_parser("doctor", help="check the installation")
    doctor.add_argument("--now", help=argparse.SUPPRESS)
    sub.add_parser("version")
    a = ap.parse_args(argv)
    if a.cmd == "version":
        print(__version__)
        return 0
    return globals()[f"cmd_{a.cmd}"](a.home.expanduser().resolve(), a)
