"""FL Multiplayer app: the window non-technical people use.

Start a room or type a room code, click Join, and keep this window open next
to FL Studio. Everything else (installing FL scripts, the MIDI link, the
server connection, notes alerts, sharing the project) happens from here.
"""

import asyncio
import json
import os
import platform
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import flm_bridge  # noqa: E402
from flm_bridge import BUILD, DEFAULT_HOME, FROM_FL, TO_FL, Bridge, MidiLink, fl_settings_dir, run_bridge  # noqa: E402
from version import __version__  # noqa: E402

APP_NAME = "FL Multiplayer"
SETTINGS = os.path.join(DEFAULT_HOME, "settings.json")
LOOPMIDI_URL = "https://www.tobias-erichsen.de/software/loopmidi.html"
LOOPMIDI_PATHS = [
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Tobias Erichsen", "loopMIDI", "loopMIDI.exe"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tobias Erichsen", "loopMIDI", "loopMIDI.exe"),
]


def find_loopmidi():
    for path in LOOPMIDI_PATHS:
        if os.path.exists(path):
            return path
    return None
IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"


def default_server():
    """The room server baked into this build (written by the build), or empty."""
    for base in (getattr(sys, "_MEIPASS", None), HERE):
        if base:
            path = os.path.join(base, "default_server.txt")
            if os.path.exists(path):
                with open(path) as fh:
                    return fh.read().strip()
    return ""


def read_guide():
    for base in (getattr(sys, "_MEIPASS", None), os.path.dirname(HERE)):
        if base:
            path = os.path.join(base, "docs", "first-time-setup.md")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    return fh.read().replace("**", "")
    return "The setup guide is missing from this copy."


def normalize_server(address):
    """Turns what people type into a WebSocket URL.

    Bare hosts with a port, IP addresses and localhost are plain ws:// (that's
    what the server speaks); other bare host names are assumed to sit behind HTTPS.
    """
    address = address.strip().rstrip("/")
    lower = address.lower()
    if lower.startswith("http://"):
        return "ws://" + address[7:]
    if lower.startswith("https://"):
        return "wss://" + address[8:]
    if "://" in address:
        return address
    host = address.split("/")[0]
    hostname = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    is_ip = hostname.replace(".", "").isdigit()
    if ":" in host or is_ip or hostname in ("localhost", "127.0.0.1"):
        if ":" not in host:
            address += ":8765"
        return "ws://" + address
    return "wss://" + address


def resolve_settings_folder(path):
    """Accepts Settings itself or any parent of it (Documents, Image-Line, FL Studio)."""
    path = os.path.normpath(path)
    for c in (path,
              os.path.join(path, "Settings"),
              os.path.join(path, "FL Studio", "Settings"),
              os.path.join(path, "Image-Line", "FL Studio", "Settings")):
        if os.path.basename(c) == "Settings" and os.path.isdir(c):
            return c
    return None


TYPING_KEYBOARD = "Computer keyboard (A-K keys)"
# FL Studio's typing keyboard layout: white keys on A S D F G H J K, black keys on W E T Y U.
TYPING_KEYS = {"a": 0, "w": 1, "s": 2, "e": 3, "d": 4, "f": 5, "t": 6, "g": 7, "y": 8, "h": 9,
               "u": 10, "j": 11, "k": 12, "o": 13, "l": 14}


def load_settings():
    try:
        with open(SETTINGS) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_settings(data):
    os.makedirs(DEFAULT_HOME, exist_ok=True)
    with open(SETTINGS, "w") as fh:
        json.dump(data, fh, indent=2)


def open_with_system(path):
    if IS_WIN:
        os.startfile(path)  # noqa: S606 (opens with FL Studio if .flp/.zip are associated)
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def check_ports():
    """Returns (ok, message) about the virtual MIDI ports."""
    try:
        import mido
        if IS_MAC:
            return True, "MIDI link: ready (created automatically on Mac)"
        outs, ins = mido.get_output_names(), mido.get_input_names()
    except Exception as e:
        return False, "MIDI link: not available (%s)" % e
    missing = [n for n, names in ((TO_FL, outs), (FROM_FL, ins)) if not any(x.startswith(n) for x in names)]
    if missing:
        return False, "MIDI link: missing loopMIDI ports %s" % " and ".join("'%s'" % m for m in missing)
    return True, "MIDI link: ready"


class AsyncThread:
    """An asyncio loop on a background thread, so the window never freezes."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


class App:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.worker = AsyncThread()
        self.events = []  # filled from the async thread, drained by the Tk thread
        self.lock = threading.Lock()
        self.bridge = None
        self.session = None
        self.link = None

        root.title("%s %s  (build %d)" % (APP_NAME, __version__, BUILD))
        root.minsize(460, 560)
        root.geometry("480x620")
        style = ttk.Style()
        style.configure("Code.TLabel", font=("Helvetica", 26, "bold"))
        style.configure("Title.TLabel", font=("Helvetica", 18, "bold"))
        style.configure("Alert.TLabel", background="#fff3b0", foreground="#1d1d1f", padding=8)

        self.home = ttk.Frame(root, padding=16)
        self.room = ttk.Frame(root, padding=16)
        self.build_home()
        self.build_room()
        self.show(self.home)
        self.open_link()
        self.refresh_checks()
        root.after(100, self.drain)
        if IS_WIN and not self.ports_ok:
            root.after(600, self.loopmidi_wizard)
        root.protocol("WM_DELETE_WINDOW", self.quit)

    # -- screens ---------------------------------------------------------------

    def show(self, frame):
        for f in (self.home, self.room):
            f.pack_forget()
        frame.pack(fill="both", expand=True)

    def build_home(self):
        f = self.home
        ttk.Label(f, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, text="Make music in the same FL Studio project with friends.").pack(anchor="w", pady=(0, 12))

        checks = ttk.LabelFrame(f, text="Before you start", padding=10)
        checks.pack(fill="x")
        self.scripts_label = ttk.Label(checks, text="", wraplength=300)
        self.scripts_label.grid(row=0, column=0, sticky="w")
        self.scripts_btn = ttk.Button(checks, text="Change folder...", command=self.pick_fl_settings)
        self.scripts_btn.grid(row=0, column=1, sticky="e")
        self.ports_label = ttk.Label(checks, text="", wraplength=300)
        self.ports_label.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.ports_btn = ttk.Button(checks, text="Set up MIDI link...", command=self.loopmidi_wizard)
        self.ports_btn.grid(row=1, column=1, sticky="e", pady=(6, 0))
        ttk.Button(checks, text="Check again", command=self.refresh_checks).grid(row=2, column=1, sticky="e", pady=(6, 0))
        ttk.Button(checks, text="First-time FL setup (2 min)", command=self.show_guide).grid(
            row=2, column=0, sticky="w", pady=(6, 0))
        checks.columnconfigure(0, weight=1)

        ttk.Label(f, text="Your name (others see it)").pack(anchor="w", pady=(16, 2))
        self.name_var = tk.StringVar(value=self.settings.get("name", ""))
        ttk.Entry(f, textvariable=self.name_var).pack(fill="x")

        ttk.Button(f, text="Start a new room", command=self.start_room).pack(fill="x", pady=(16, 4))
        ttk.Label(f, text="or join a friend's room with their code:").pack(anchor="w", pady=(8, 2))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.code_var = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.code_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self.join_room())
        ttk.Button(row, text="Join", command=self.join_room).pack(side="left", padx=(6, 0))

        adv = ttk.LabelFrame(f, text="Advanced", padding=8)
        adv.pack(fill="x", side="bottom", pady=(16, 0))
        ttk.Label(adv, text="Server address").pack(anchor="w")
        self.server_var = tk.StringVar(value=self.settings.get("server") or default_server())
        ttk.Entry(adv, textvariable=self.server_var).pack(fill="x")

    def build_room(self):
        f = self.room
        ttk.Label(f, text="Room code").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.code_label = ttk.Label(row, text="...", style="Code.TLabel")
        self.code_label.pack(side="left")
        ttk.Button(row, text="Copy", command=self.copy_code).pack(side="right")
        ttk.Label(f, text="Send this code to your friends. They type it in their FL Multiplayer and click Join.",
                  wraplength=420).pack(anchor="w", pady=(0, 10))

        self.server_status = ttk.Label(f, text="Server: connecting...")
        self.server_status.pack(anchor="w")
        self.fl_status = ttk.Label(f, text="FL Studio: waiting. Open FL Studio (or restart it).")
        self.fl_status.pack(anchor="w")
        self.people_label = ttk.Label(f, text="", wraplength=420)
        self.people_label.pack(anchor="w", pady=(6, 6))

        self.alert = ttk.Label(f, text="", style="Alert.TLabel", wraplength=420)
        self.alert.bind("<Button-1>", lambda e: self.alert.pack_forget())

        buttons = ttk.Frame(f)
        buttons.pack(fill="x", pady=(6, 6))
        ttk.Button(buttons, text="Share my project...", command=self.share).pack(side="left")
        ttk.Button(buttons, text="Use my version", command=self.publish).pack(side="left", padx=6)
        ttk.Button(buttons, text="Leave room", command=self.leave).pack(side="right")
        self.undo_btn = ttk.Button(buttons, text="Undo swap", command=self.undo_swap)

        jam = ttk.LabelFrame(f, text="Live keys jam", padding=8)
        jam.pack(fill="x", pady=(4, 6))
        ttk.Label(jam, text="Your keyboard:").pack(side="left")
        self.kb_var = tk.StringVar()
        self.kb_combo = ttk.Combobox(jam, textvariable=self.kb_var, state="readonly", width=22,
                                     postcommand=self.refresh_keyboards)
        self.kb_combo.pack(side="left", padx=6)
        self.kb_btn = ttk.Button(jam, text="Share", command=self.toggle_keys)
        self.kb_btn.pack(side="left")
        self.keyboard = None
        self.last_playing = {}

        together = ttk.LabelFrame(f, text="Together", padding=8)
        together.pack(fill="x", pady=(0, 6))
        self.transport_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(together, text="Play/Stop together", variable=self.transport_var,
                        command=self.set_transport_link).pack(side="left")
        ttk.Label(together, text="   Follow:").pack(side="left")
        self.follow_var = tk.StringVar(value="Nobody")
        self.follow_combo = ttk.Combobox(together, textvariable=self.follow_var, state="readonly", width=14)
        self.follow_combo.pack(side="left", padx=6)
        self.follow_combo.bind("<<ComboboxSelected>>", lambda e: self.set_follow())
        self.people_list = []

        self.log = tk.Text(f, width=56, height=12, wrap="word", state="disabled", relief="flat",
                           background="#f4f4f4", foreground="#1d1d1f", insertbackground="#1d1d1f")
        self.log.pack(fill="both", expand=True)

    # -- MIDI link ----------------------------------------------------------------

    def open_link(self):
        """Opens the MIDI ports as soon as the app starts, so FL Studio can see them
        (on a Mac they only exist while the app is open). Stays open between rooms."""
        if self.link is not None:
            return

        async def make():
            return MidiLink(asyncio.get_running_loop())

        try:
            self.link = self.worker.submit(make()).result(timeout=10)
            self.link_error = None
        except Exception as e:
            self.link = None
            self.link_error = str(e)

    # -- checks ----------------------------------------------------------------

    def refresh_checks(self):
        saved = self.settings.get("fl_settings")
        if saved:
            # Fix up folders saved by older builds (e.g. "Image-Line" instead of its Settings folder).
            saved = resolve_settings_folder(saved) or None
            self.settings["fl_settings"] = saved
        settings_dir = fl_settings_dir(saved)
        if os.path.isdir(settings_dir):
            try:
                hw, _ = flm_bridge.install_scripts(settings_dir)
                self.scripts_label.config(text="✓ FL Studio scripts installed in %s. If FL doesn't list "
                                          "'FL Multiplayer', click 'Update MIDI scripts' in its MIDI settings "
                                          "or restart FL." % hw)
            except OSError as e:
                self.scripts_label.config(text="✗ Couldn't install FL scripts: %s" % e)
                self.scripts_btn.grid()
        else:
            self.scripts_label.config(text="✗ Couldn't find FL Studio's settings folder")
            self.scripts_btn.grid()
        self.open_link()
        if self.link is not None:
            ok, msg = True, ("MIDI link: ready. FL Studio can now see 'FLM to FL' (restart FL or Rescan if it "
                             "was already open)." if IS_MAC else "MIDI link: ready")
        else:
            ok, msg = check_ports()
            if ok:  # ports exist but we couldn't open them, e.g. another app holds them
                ok, msg = False, "MIDI link: couldn't open the ports (%s)" % self.link_error
        self.ports_ok = ok
        self.ports_label.config(text=("✓ " if ok else "✗ ") + msg)
        if ok or IS_MAC:
            self.ports_btn.grid_remove()
        else:
            self.ports_btn.grid()

    def loopmidi_wizard(self):
        """Walks Windows users through installing loopMIDI and making the two ports."""
        if getattr(self, "wizard", None) is not None and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        win = self.wizard = tk.Toplevel(self.root)
        win.title("Set up the MIDI link")
        f = ttk.Frame(win, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="One-time setup: the MIDI link", style="Title.TLabel").pack(anchor="w")
        ttk.Label(f, wraplength=420, text="FL Multiplayer talks to FL Studio through a free tool called "
                  "loopMIDI. This takes about a minute and you only do it once.").pack(anchor="w", pady=(4, 12))

        step1 = ttk.LabelFrame(f, text="1. Install loopMIDI", padding=8)
        step1.pack(fill="x")
        s1 = ttk.Label(step1, wraplength=400)
        s1.pack(anchor="w")
        row1 = ttk.Frame(step1)
        row1.pack(fill="x", pady=(6, 0))
        ttk.Button(row1, text="Download loopMIDI", command=lambda: webbrowser.open(LOOPMIDI_URL)).pack(side="left")
        open_btn = ttk.Button(row1, text="Open loopMIDI", command=self.launch_loopmidi)
        open_btn.pack(side="left", padx=6)

        step2 = ttk.LabelFrame(f, text="2. Make two ports in loopMIDI", padding=8)
        step2.pack(fill="x", pady=(10, 0))
        ttk.Label(step2, wraplength=400, text="In loopMIDI, paste each name into the 'New port-name' box "
                  "at the bottom and click the + button.").pack(anchor="w")
        port_labels = {}
        for name in (TO_FL, FROM_FL):
            row = ttk.Frame(step2)
            row.pack(fill="x", pady=(6, 0))
            port_labels[name] = ttk.Label(row, text="○  " + name, width=24)
            port_labels[name].pack(side="left")
            ttk.Button(row, text="Copy name", command=lambda n=name: self.copy_text(n)).pack(side="left")

        step3 = ttk.LabelFrame(f, text="3. Keep loopMIDI running", padding=8)
        step3.pack(fill="x", pady=(10, 0))
        ttk.Label(step3, wraplength=400, text="Tip: right-click loopMIDI's icon near the clock and turn on "
                  "'Autostart', so it's always there. Then restart FL Studio (or click 'Rescan devices' in "
                  "its MIDI settings).").pack(anchor="w")

        status = ttk.Label(f, text="", wraplength=420)
        status.pack(anchor="w", pady=(12, 0))
        ttk.Button(f, text="Close", command=win.destroy).pack(anchor="e", pady=(8, 0))

        def poll():
            if not win.winfo_exists():
                return
            installed = find_loopmidi() is not None
            s1.config(text="✓ loopMIDI is installed." if installed else
                      "Click Download, then run the installer with the default options.")
            if installed:
                open_btn.state(["!disabled"])
            else:
                open_btn.state(["disabled"])
            try:
                import mido
                outs, ins = mido.get_output_names(), mido.get_input_names()
            except Exception:
                outs, ins = [], []
            found = {TO_FL: any(x.startswith(TO_FL) for x in outs),
                     FROM_FL: any(x.startswith(FROM_FL) for x in ins)}
            for n, ok in found.items():
                port_labels[n].config(text=("✓  " if ok else "○  ") + n)
            if all(found.values()):
                status.config(text="✓ All set! You can close this window.")
                self.refresh_checks()
                return
            status.config(text="Waiting for the two ports... (this updates by itself)")
            win.after(2000, poll)

        poll()

    def launch_loopmidi(self):
        path = find_loopmidi()
        if path:
            subprocess.Popen([path])

    def copy_text(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def show_guide(self):
        win = tk.Toplevel(self.root)
        win.title("First-time FL Studio setup")
        text = tk.Text(win, width=70, height=34, wrap="word", padx=12, pady=12)
        text.pack(fill="both", expand=True)
        text.insert("1.0", read_guide())
        text.config(state="disabled")

    def pick_fl_settings(self):
        messagebox.showinfo(APP_NAME, "Pick FL Studio's 'Settings' folder. It's usually in "
                            "Documents > Image-Line > FL Studio > Settings. In FL Studio you can see it under "
                            "Options > File settings > User data folder.")
        path = filedialog.askdirectory(title="FL Studio Settings folder")
        if path:
            found = resolve_settings_folder(path)
            if not found:
                messagebox.showerror(APP_NAME, "That folder doesn't look like FL Studio's Settings folder. "
                                     "Pick the folder named 'Settings' inside Image-Line > FL Studio.")
                return
            self.settings["fl_settings"] = found
            save_settings(self.settings)
            self.refresh_checks()

    # -- joining -----------------------------------------------------------------

    def start_room(self):
        self.begin(room=None, create=True)

    def join_room(self):
        code = self.code_var.get().strip()
        if not code:
            messagebox.showinfo(APP_NAME, "Type the room code your friend sent you.")
            return
        self.begin(room=code, create=False)

    def begin(self, room, create):
        name = self.name_var.get().strip()
        server = self.server_var.get().strip()
        if not name:
            messagebox.showinfo(APP_NAME, "Type your name first.")
            return
        if not server:
            messagebox.showinfo(APP_NAME, "This copy has no server set. Ask whoever sent it to you for the "
                                "server address and put it under Advanced.")
            return
        if not self.ports_ok and not IS_MAC:
            if not messagebox.askyesno(APP_NAME, "The MIDI link isn't set up yet, so FL Studio won't sync.\n\n"
                                       "Open the room anyway?"):
                return
        self.settings.update(name=name[:24], server=server)
        save_settings(self.settings)
        server = normalize_server(server)
        self.code_label.config(text="..." if create else room.upper())
        self.clear_log()
        self.show(self.room)
        self.session = self.worker.submit(self.run_session(server, room, create, name[:24]))
        self.session.add_done_callback(lambda fut: self.post("ended", fut))

    async def run_session(self, server, room, create, name):
        link = self.link
        if link is None:
            self.post("log", "MIDI link not available (%s). FL Studio won't sync until it's fixed."
                      % getattr(self, "link_error", "unknown"))
        self.bridge = Bridge(link.send if link else (lambda data: None), name=name)
        self.bridge.listener = self.post
        if link:
            self.bridge.fl_note_out = link.send_note
        if link:
            await run_bridge(self.bridge, link, server, room, create=create)
        else:
            await flm_bridge.connect_loop(self.bridge, server, room, "", name, create=create)

    # -- events from the async thread -------------------------------------------------

    def post(self, kind, payload):
        with self.lock:
            self.events.append((kind, payload))

    def drain(self):
        with self.lock:
            events, self.events = self.events, []
        for kind, payload in events:
            self.on_event(kind, payload)
        self.root.after(100, self.drain)

    def on_event(self, kind, payload):
        if kind == "log":
            self.write_log(payload)
        elif kind == "room":
            self.code_label.config(text=payload)
        elif kind == "server":
            self.server_status.config(text="Server: connected ✓" if payload else "Server: reconnecting...")
        elif kind == "fl":
            self.fl_status.config(text="FL Studio: connected ✓" if payload else
                                  "FL Studio: waiting. Open FL Studio (or restart it).")
        elif kind == "people":
            lines = []
            for p in payload:
                ctx = p.get("ctx") or {}
                where = " · ".join(x for x in (ctx.get("window"), ctx.get("pattern")) if x)
                build = ctx.get("app")
                tag = "  (build %s)" % build if build is not None else "  (old build)" if ctx else ""
                if ctx.get("fl"):
                    tag += "  FL %s" % ".".join(str(ctx["fl"]).split(".")[:3])
                lines.append("● %s%s%s" % (p["name"], tag, "  —  " + where if where else ""))
            self.people_label.config(text="In the room:\n" + "\n".join(lines))
            self.people_list = payload
            me = self.bridge.me if self.bridge else None
            self.follow_combo["values"] = ["Nobody"] + [p["name"] for p in payload if p["id"] != me]
        elif kind == "alert":
            self.alert.config(text=payload + "  (click to hide)")
            self.alert.pack(fill="x", pady=(4, 4), before=self.log)
            self.root.bell()
        elif kind == "project":
            if not payload["mine"] and messagebox.askyesno(
                    APP_NAME, "%s shared their project.\n\nOpen it in FL Studio now?" % payload["by"]):
                open_with_system(payload["path"])
        elif kind == "error":
            messagebox.showerror(APP_NAME, payload)
        elif kind == "playing":
            import time
            now = time.time()
            if now - self.last_playing.get(payload, 0) > 8:
                self.last_playing[payload] = now
                self.write_log("🎹 %s is playing" % payload)
        elif kind == "snapshot":
            self.undo_btn.pack(side="left", padx=6)
        elif kind == "ended":
            self.show(self.home)
            fut = payload
            if not fut.cancelled() and fut.exception() is not None:
                import traceback
                err = fut.exception()
                detail = "".join(traceback.format_exception(type(err), err, err.__traceback__))
                say_error(detail)
                messagebox.showerror(APP_NAME, "The room stopped because of an error:\n\n%s: %s\n\n"
                                     "Details were saved to %s" % (type(err).__name__, err, LOG_FILE))

    # -- together -------------------------------------------------------------------------

    def set_transport_link(self):
        if self.bridge:
            self.bridge.link_transport = bool(self.transport_var.get())

    def set_follow(self):
        if not self.bridge:
            return
        name = self.follow_var.get()
        pid = next((p["id"] for p in self.people_list if p["name"] == name and p["id"] != self.bridge.me), None)
        self.worker.loop.call_soon_threadsafe(self.bridge.set_follow, pid)
        self.write_log("Following %s: your FL opens the pattern they open." % name if pid else "Not following anyone.")

    # -- live keys -----------------------------------------------------------------------

    def refresh_keyboards(self):
        try:
            import mido
            names = [n for n in mido.get_input_names() if not n.startswith(("FLM to FL", "FLM from FL"))]
        except Exception:
            names = []
        self.kb_combo["values"] = [TYPING_KEYBOARD] + names

    def start_typing_keyboard(self):
        """Plays notes from this window's keys: for trying the jam without a MIDI keyboard."""
        loop, bridge, root = self.worker.loop, self.bridge, self.root
        down = set()
        state = {"octave": 60}

        def note_for(event):
            key = (event.keysym or "").lower()
            if key in TYPING_KEYS:
                return state["octave"] + TYPING_KEYS[key]
            return None

        def press(event):
            key = (event.keysym or "").lower()
            if key in ("z", "x"):
                state["octave"] = max(24, min(96, state["octave"] + (-12 if key == "z" else 12)))
                self.write_log("Octave: C%d" % (state["octave"] // 12 - 1))
                return
            n = note_for(event)
            if n is not None and n not in down:  # ignore key auto-repeat
                down.add(n)
                asyncio.run_coroutine_threadsafe(bridge.local_note(n, 100), loop)

        def release(event):
            n = note_for(event)
            if n is not None and n in down:
                down.discard(n)
                asyncio.run_coroutine_threadsafe(bridge.local_note(n, 0), loop)

        ids = (root.bind("<KeyPress>", press, add="+"), root.bind("<KeyRelease>", release, add="+"))

        class Typing:
            def close(self_inner):
                root.unbind("<KeyPress>", ids[0])
                root.unbind("<KeyRelease>", ids[1])
                for n in list(down):
                    asyncio.run_coroutine_threadsafe(bridge.local_note(n, 0), loop)

        self.keyboard = Typing()
        self.kb_btn.config(text="Stop")
        self.write_log("Computer keyboard on: click this window, then play A S D F G H J K (black keys "
                       "W E T Y U, Z/X change octave). You hear it in FL on your selected channel, and so "
                       "does everyone in the room.")
        self.root.focus_force()

    def toggle_keys(self):
        if self.keyboard is not None:
            try:
                self.keyboard.close()
            except Exception:
                pass
            self.keyboard = None
            self.kb_btn.config(text="Share")
            self.write_log("Stopped sharing your keyboard. Turn it back on in FL's MIDI settings to play solo.")
            return
        name = self.kb_var.get()
        if name == TYPING_KEYBOARD and self.bridge:
            self.start_typing_keyboard()
            return
        if not name or name.startswith("("):
            messagebox.showinfo(APP_NAME, "Plug in a MIDI keyboard and pick it from the list.")
            return
        if not self.bridge:
            return
        if not messagebox.askokcancel(
                APP_NAME, "FL Multiplayer will take over '%s' and pass it on to FL Studio, so you still "
                "hear (and can record) yourself, and your friends hear you live.\n\n"
                "First, in FL Studio's MIDI settings, turn OFF '%s' in the Input list "
                "(otherwise you'd hear every note twice, or on Windows it can't be shared).\n\n"
                "Done that?" % (name, name)):
            return
        import mido
        loop, bridge = self.worker.loop, self.bridge

        def on_key(msg):
            if msg.type in ("note_on", "note_off"):
                vel = msg.velocity if msg.type == "note_on" else 0
                asyncio.run_coroutine_threadsafe(bridge.local_note(msg.note, vel), loop)

        try:
            self.keyboard = mido.open_input(name, callback=on_key)
        except Exception as e:
            messagebox.showerror(APP_NAME, "Couldn't open '%s': %s\n\nIs it still turned on in FL's MIDI "
                                 "settings? Turn it off there, then try again." % (name, e))
            return
        self.kb_btn.config(text="Stop")
        self.write_log("Sharing '%s'. Your friends hear you on the channel you have selected in FL." % name)

    # -- room actions ------------------------------------------------------------------

    def copy_code(self):
        if self.code_label.cget("text") == "...":
            self.write_log("No room code yet: the app hasn't reached the server.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.code_label.cget("text"))
        self.write_log("Room code copied. Paste it to your friends.")

    def share(self):
        if not self.bridge:
            return
        messagebox.showinfo(APP_NAME, "Tip: in FL Studio use File > Export > Project data files... first. "
                            "That makes a .zip with your samples inside, so your friends hear the same sounds.")
        path = filedialog.askopenfilename(title="Pick your project (.zip or .flp)",
                                          filetypes=[("FL Studio project", "*.zip *.flp"), ("All files", "*")])
        if path:
            self.worker.submit(self.bridge.command('share "%s"' % path))

    def publish(self):
        if self.bridge and messagebox.askyesno(
                APP_NAME, "Make the project open in your FL Studio the room's version?\n\n"
                "Everyone's mixer, knobs, tempo, names and steps change to yours. Notes and the "
                "playlist aren't touched. The values before the swap are saved, and anyone can "
                "click 'Undo swap' to bring them back.\n\n"
                "Do this after everyone has opened the same project file."):
            self.worker.submit(self.bridge.command("publish"))

    def undo_swap(self):
        if self.bridge and messagebox.askyesno(
                APP_NAME, "Bring back everyone's values from before the last swap?"):
            self.worker.submit(self.bridge.command("undo-swap"))

    def leave(self):
        if self.keyboard is not None:
            self.toggle_keys()
        if self.session:
            self.session.cancel()
            self.worker.loop.call_soon_threadsafe(self.cancel_all)
        self.show(self.home)

    def cancel_all(self):
        for t in asyncio.all_tasks(self.worker.loop):
            t.cancel()

    def quit(self):
        self.leave()
        if self.link:
            self.link.close()
        self.root.after(200, self.root.destroy)

    # -- log ----------------------------------------------------------------------------

    def write_log(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")


LOG_FILE = os.path.join(os.path.expanduser("~"), "FLMultiplayer.log")


def say_error(text):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except OSError:
        pass
    print(text, file=sys.stderr, flush=True)


def main():
    # A windowed app has no console: keep what it prints in a log file too.
    try:
        log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None or not sys.stdout.isatty():
            sys.stdout = log
            sys.stderr = log
    except OSError:
        pass
    print("%s %s (build %d) on %s %s, Python %s" % (APP_NAME, __version__, BUILD, platform.system(),
                                                    platform.release(), platform.python_version()), flush=True)
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
