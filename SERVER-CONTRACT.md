# Running under Local Server Manager

Local Server Manager is a Windows system-tray app that starts, stops, monitors and logs local
servers. This document is the **contract**: what the manager gives your app, and what your app
must do to be managed cleanly. Drop a copy of this file into any project you want it to run.

## What the manager does for you

- **Launches your app** — runs one `command` through the shell (`cmd`) in a `cwd` you specify,
  with `windowsHide: true`. Anything you'd type in a terminal works: `python serve.py`,
  `npm run dev`, `./app.exe --flag`.
- **Environment** — your process inherits the manager's environment, plus any per-server `env`
  overrides.
- **Status** — reports `running` / `starting` / `stopped` / `error`, plus PID and uptime.
  If you declare a `port`, it TCP-connects to `127.0.0.1:<port>`: process alive **and** port
  accepting = `running`; process alive but port closed = `starting`.
- **Logs** — captures stdout **and** stderr, timestamps each chunk, keeps the last 500 lines in
  memory for the in-app viewer and appends everything to `logs/<id>.log`.
- **Stop / restart** — kills the **whole process tree** with SIGKILL (so `npm`-style launchers
  that spawn children die properly). Restart = stop, wait 400 ms, start.
- **Open in browser** — if a port is declared, opens `http://127.0.0.1:<port>`.
- **Auto-start** — servers marked `autostart` launch with the manager; the manager itself can be
  registered to launch at Windows login.
- **Shutdown** — quitting the manager stops every server it started.

## What your app must do

1. **Start with a single command, non-interactively.** No prompts, no menus, no waiting on stdin —
   stdin is not connected to a terminal. Put any setup (install, migrate, build) behind that one
   command or do it beforehand.
2. **Run in the foreground.** Do not daemonise, fork-and-exit, or hand off to a background service.
   The manager tracks your process; if it exits, you're reported as stopped or errored.
3. **Listen on a fixed, known port** (if it's a server at all). No random/ephemeral ports —
   the port is declared in config and is what status checks and *Open in browser* use.
   Bind to `127.0.0.1` or `0.0.0.0`; an IPv6-only bind will read as not running.
4. **Log to stdout/stderr**, unbuffered where possible, and don't require a TTY.
   - Python: `python -u app.py` or set `PYTHONUNBUFFERED=1`.
   - Avoid ANSI colour/spinners — they end up as noise in the log file.
5. **Survive a hard kill.** Termination is SIGKILL on the process tree — no graceful-shutdown
   window. Don't rely on cleanup-on-exit handlers; make startup idempotent (no stale lock files,
   no "port already in use" from your own leftovers), so a restart always works.
6. **Exit non-zero on failure**, and print the reason before exiting. A non-zero exit is what
   surfaces as `error` in the dashboard.
7. **Be path-independent of the manager.** Resolve your own paths relative to your `cwd` or use
   absolute paths — the manager sets `cwd` but nothing else about your layout.

## Registration entry

Your app is registered as one JSON object in the manager's `servers.json` (or via **+ Add server**
in its dashboard):

```jsonc
{
  "id": "my-app",              // optional; slugged from the name if omitted, must be unique
  "name": "My App",            // display name
  "command": "npm run dev",    // exactly what you'd type in a terminal
  "cwd": "B:/repos/my-app",    // forward slashes; must exist or start fails
  "port": 3000,                // optional; enables port status + open-in-browser
  "autostart": true,           // start when the manager launches
  "env": { "NODE_ENV": "development" }  // optional; merged over the inherited environment
}
```

Notes:
- `env` is honoured by the engine but is **not** editable in the dashboard UI — hand-edit
  `servers.json` for it.
- `servers.json` is read once at startup and rewritten wholesale on any in-app change, so restart
  the manager after hand-editing, and don't hand-edit while it's running.

## Useful things to expose

Not required, but they make your app nicer to manage:

- A **health endpoint** (`GET /health` → 200) for a quick manual check beyond "port is open".
- A **startup line** naming the URL it's serving, e.g. `Listening on http://127.0.0.1:3000` —
  it lands in the log and confirms the declared port matches reality.
- A `--port` flag or `PORT` env var so the declared port can be changed in one place.
