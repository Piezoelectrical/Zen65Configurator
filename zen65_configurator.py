"""
Zen65 Configurator - a small desktop replacement for VIA.
Remap keys on every layer and change RGB lighting on VIA-compatible keyboards
such as the WOBKEY Zen65 (connect it with the USB cable).
"""
import colorsys
import json
import os
import sys
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

import zen65_core as core

APP_NAME = "Zen65 Configurator"
UNIT = 52          # pixels per key unit
PAD = 3

BG = "#1b1d22"
KEY = "#2d3139"
KEY_SEL = "#e8613c"
KEY_TEXT = "#f2f2f2"
KEY_TRNS = "#23262c"


def config_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    d = os.path.join(base, "Zen65Configurator")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "config.json")


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1100x760")
        self.minsize(900, 600)
        self.configure(bg=BG)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        self.cfg = load_config()
        self.kb = None
        self.defn = None
        self.devices = []
        self.kc = core.KeycodeSet(12)
        self.keymap = None
        self.layer = tk.IntVar(value=0)
        self.layer_count = 0
        self.selected = None          # (row, col)
        self.layout_choice = {}
        self.light_values = {}        # id string -> int (first byte) for showIf
        self.light_widgets = []
        self._pending = {}
        self._hit = []
        self.hid_log = []

        self._build_ui()
        self.refresh_devices()
        last = self.cfg.get("definition")
        if last and os.path.exists(last):
            self.load_definition(last, quiet=True)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Keyboard:").pack(side="left")
        self.dev_combo = ttk.Combobox(top, state="readonly", width=42)
        self.dev_combo.pack(side="left", padx=4)
        ttk.Button(top, text="Refresh", command=self.refresh_devices).pack(side="left")
        self.connect_btn = ttk.Button(top, text="Connect", command=self.toggle_connect)
        self.connect_btn.pack(side="left", padx=4)
        ttk.Button(top, text="Load VIA JSON…", command=self.pick_definition).pack(side="left", padx=(16, 4))
        self.def_label = ttk.Label(top, text="No definition loaded")
        self.def_label.pack(side="left", padx=4)

        menu = tk.Menu(self)
        filem = tk.Menu(menu, tearoff=0)
        filem.add_command(label="Load VIA JSON…", command=self.pick_definition)
        filem.add_separator()
        filem.add_command(label="Back up keymap…", command=self.export_keymap)
        filem.add_command(label="Restore keymap…", command=self.import_keymap)
        filem.add_separator()
        filem.add_command(label="Quit", command=self.destroy)
        menu.add_cascade(label="File", menu=filem)
        helpm = tk.Menu(menu, tearoff=0)
        helpm.add_command(label="Diagnostics…", command=self.show_diagnostics)
        menu.add_cascade(label="Help", menu=helpm)
        self.config(menu=menu)

        self.status = ttk.Label(self, text="", anchor="w", padding=(10, 4), relief="sunken")
        self.status.pack(fill="x", side="bottom")

        self.pages = ttk.Notebook(self)
        self.pages.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # ---- Keymap page
        kp = ttk.Frame(self.pages, padding=6)
        self.pages.add(kp, text="Keymap")
        bar = ttk.Frame(kp)
        bar.pack(fill="x")
        ttk.Label(bar, text="Layer:").pack(side="left")
        self.layer_bar = ttk.Frame(bar)
        self.layer_bar.pack(side="left", padx=4)
        self.options_bar = ttk.Frame(bar)
        self.options_bar.pack(side="right")

        self.canvas = tk.Canvas(kp, bg=BG, highlightthickness=0, height=5 * UNIT + 20)
        self.canvas.pack(fill="x", pady=6)
        self.canvas.bind("<Configure>", lambda e: self.draw_keyboard())

        info = ttk.Frame(kp)
        info.pack(fill="x")
        self.sel_label = ttk.Label(info, text="Click a key, then pick what it should do below. To change what Fn + a key "
                                         "does, choose the Fn layer first.")
        self.sel_label.pack(side="left")

        self.picker = ttk.Notebook(kp)
        self.picker.pack(fill="both", expand=True, pady=(6, 0))
        self._build_picker()

        # ---- Lighting page
        self.light_page = ttk.Frame(self.pages, padding=12)
        self.pages.add(self.light_page, text="Lighting")
        self.preview = tk.Canvas(self.light_page, bg="#0d0e11", highlightthickness=0, height=230)
        self.preview.pack(fill="x")
        self.preview_caption = ttk.Label(self.light_page, text="", padding=(0, 4))
        self.preview_caption.pack(anchor="w")
        self.light_frame = ttk.Frame(self.light_page)
        self.light_frame.pack(fill="both", expand=True, anchor="n")
        lb = ttk.Frame(self.light_page)
        lb.pack(fill="x", pady=8)
        ttk.Button(lb, text="Reload from keyboard", command=self.read_lighting).pack(side="left")
        ttk.Button(lb, text="Save to keyboard", command=self.save_lighting).pack(side="left", padx=6)
        self.light_note = ttk.Label(lb, text="")
        self.light_note.pack(side="left", padx=8)


    def _grid_buttons(self, parent, names, cols=14):
        f = ttk.Frame(parent, padding=6)
        for i, n in enumerate(names):
            if isinstance(n, tuple):
                label, code = n
            else:
                code = self.kc.parse(n)
                label = self.kc.label(code) or "(none)"
            b = ttk.Button(f, text=label.replace("\n", " "), width=max(9, min(22, len(label) + 2)),
                           command=lambda c=code: self.assign(c))
            b.grid(row=i // cols, column=i % cols, padx=2, pady=2, sticky="ew")
        return f

    def _build_picker(self):
        for t in self.picker.tabs():
            self.picker.forget(t)
        kc = self.kc
        self.picker.add(self._grid_buttons(self.picker, core.PICKER_BASIC), text="Basic")
        self.picker.add(self._grid_buttons(self.picker, core.PICKER_NAV), text="Nav / F-keys")
        self.picker.add(self._grid_buttons(self.picker, core.PICKER_MEDIA), text="Media")
        self.picker.add(self._grid_buttons(self.picker, core.PICKER_NUMPAD), text="Numpad")

        n = max(self.layer_count, 4)
        lf2 = ttk.Frame(self.picker, padding=8)
        rows = (("MO", "While held, use layer"), ("TG", "Tap to turn layer on/off"),
                ("TO", "Tap to switch to layer"), ("OSL", "Next key only uses layer"),
                ("TT", "Hold for layer, tap 5x to lock"), ("DF", "Make layer the default"))
        for r, (kind, desc) in enumerate(rows):
            ttk.Label(lf2, text=desc, width=32).grid(row=r, column=0, sticky="w", pady=2)
            for l in range(n):
                ttk.Button(lf2, text="Layer %d" % l, width=9,
                           command=lambda c=kc.layer[kind] + l: self.assign(c)).grid(row=r, column=l + 1, padx=2, pady=2)
        ttk.Label(lf2, text="Dual-role keys (tap for one key, hold for a layer or modifier) can be typed on the "
                            "Any tab, e.g. LT(1,KC_SPC) or MT(LSFT,KC_ENT).",
                  foreground="#555").grid(row=len(rows), column=0, columnspan=n + 1, sticky="w", pady=(10, 0))
        self.picker.add(lf2, text="Layers")

        light = [(core.LIGHT_LABELS[k], kc.rgb_base + i) for i, k in enumerate(core.LIGHT_KEYS)]
        lf = ttk.Frame(self.picker)
        ttk.Label(lf, text="RGB keys (classic RGB_* codes):", padding=(6, 6, 0, 0)).pack(anchor="w")
        self._grid_buttons(lf, light, cols=11).pack(anchor="w")
        if kc.rm_base:
            rm = [(core.LIGHT_LABELS[k], kc.rm_base + i) for i, k in enumerate(core.LIGHT_KEYS)]
            ttk.Label(lf, text="RGB Matrix keys (newer RM_* codes - use these if the ones above do nothing):",
                      padding=(6, 6, 0, 0)).pack(anchor="w")
            self._grid_buttons(lf, rm, cols=11).pack(anchor="w")
        self.picker.add(lf, text="Lighting keys")

        special = [("Bootloader", kc.boot), ("Clear EEPROM", kc.eeclr)]
        special += [("Macro %d" % i, kc.macro_base + i) for i in range(16)]
        sf = ttk.Frame(self.picker)
        if self.defn and self.defn.custom_keycodes:
            ttk.Label(sf, text="Keyboard-specific keys (from the JSON):",
                      padding=(6, 6, 0, 0)).pack(anchor="w")
            cust = []
            for i, c in enumerate(self.defn.custom_keycodes):
                lab = (c.get("name") or c.get("shortName") or "Custom %d" % i).replace("\\n", " ")
                cust.append((lab, kc.custom_base + i))
            self._grid_buttons(sf, cust, cols=10).pack(anchor="w")
        ttk.Label(sf, text="Special:", padding=(6, 6, 0, 0)).pack(anchor="w")
        self._grid_buttons(sf, special, cols=10).pack(anchor="w")
        self.picker.add(sf, text="Special")

        af = ttk.Frame(self.picker, padding=10)
        ttk.Label(af, text="Type any keycode, e.g.  KC_A   LCTL(KC_C)   MO(2)   LT(1,KC_SPC)   "
                           "MT(LSFT,KC_ENT)   0x7C00").pack(anchor="w")
        row = ttk.Frame(af)
        row.pack(anchor="w", pady=6)
        self.any_entry = ttk.Entry(row, width=36)
        self.any_entry.pack(side="left")
        self.any_entry.bind("<Return>", lambda e: self.assign_typed())
        ttk.Button(row, text="Assign", command=self.assign_typed).pack(side="left", padx=6)
        self.picker.add(af, text="Any")

    # ------------------------------------------------------------- status
    def set_status(self, text):
        self.status.config(text=text)
        self.update_idletasks()

    def error(self, title, exc):
        self.set_status("%s: %s" % (title, exc))
        messagebox.showerror(APP_NAME, "%s\n\n%s" % (title, exc))

    # ------------------------------------------------------------ devices
    def refresh_devices(self):
        try:
            self.devices = core.list_via_devices()
        except ImportError:
            self.devices = []
            self.set_status("The hidapi library is missing - rebuild with build.bat.")
            return
        names = []
        for d in self.devices:
            names.append("%s %s  [%04X:%04X]" % (d.get("manufacturer_string") or "",
                                                  d.get("product_string") or "Keyboard",
                                                  d["vendor_id"], d["product_id"]))
        self.dev_combo["values"] = names
        if names:
            idx = 0
            if self.defn:
                for i, d in enumerate(self.devices):
                    if d["vendor_id"] == self.defn.vendor_id and d["product_id"] == self.defn.product_id:
                        idx = i
                        break
            self.dev_combo.current(idx)
            self.set_status("Found %d VIA keyboard(s). Press Connect to read it." % len(names))
            if not self.kb and self.defn:
                self.after(100, self.connect)
        else:
            self.dev_combo.set("")
            self.set_status("No VIA keyboard found. Plug the Zen65 in with the USB cable "
                            "(wired mode) and close VIA in your browser, then press Refresh.")

    def toggle_connect(self):
        if self.kb:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        i = self.dev_combo.current()
        if i < 0 or i >= len(self.devices):
            messagebox.showinfo(APP_NAME, "No keyboard selected. Plug it in and press Refresh.")
            return
        d = self.devices[i]
        if not self.defn:
            messagebox.showinfo(APP_NAME, "Load the VIA JSON file for your Zen65 first "
                                          "(WOBKEY wiki → Zen65 → Driver & Firmware).")
            self.pick_definition()
            if not self.defn:
                return
        if self.defn.vendor_id and (self.defn.vendor_id, self.defn.product_id) != \
                (d["vendor_id"], d["product_id"]):
            if not messagebox.askyesno(APP_NAME, "The loaded JSON is for %04X:%04X but this keyboard "
                                                 "is %04X:%04X.\nConnect anyway?" % (
                    self.defn.vendor_id, self.defn.product_id, d["vendor_id"], d["product_id"])):
                self.set_status("Not connected: the JSON doesn't match this keyboard. Load the right JSON.")
                return
        self.hid_log.clear()
        self.hid_log.append("device: %04X:%04X %s %s, usage page %04X usage %02X, interface %s" % (
            d["vendor_id"], d["product_id"], d.get("manufacturer_string"), d.get("product_string"),
            d.get("usage_page", 0), d.get("usage", 0), d.get("interface_number")))
        self.hid_log.append("definition: %s, matrix %dx%d" % (self.defn.name, self.defn.rows, self.defn.cols))
        step = "opening the keyboard"
        try:
            self.kb = core.ViaKeyboard(core.HidTransport(d["path"], self.hid_log))
            step = "asking for the protocol version"
            proto = self.kb.get_protocol_version()
            self.hid_log.append("protocol version: %d" % proto)
            step = "asking how many layers it has"
            self.layer_count = self.kb.get_layer_count()
            self.hid_log.append("layer count: %d" % self.layer_count)
            if not 1 <= self.layer_count <= 32:
                self.hid_log.append("layer count looks wrong, assuming 4")
                self.layer_count = 4
            self.kc = core.KeycodeSet(proto, self.defn.custom_keycodes)
            try:
                self._apply_layout_bits(self.kb.get_layout_options())
            except core.ViaError:
                pass
            step = "reading the keymap"
            self.set_status("Reading keymap…")
            try:
                self.keymap = self.kb.read_keymap(self.layer_count, self.defn.rows, self.defn.cols)
            except core.ViaError as e:
                self.hid_log.append("fast keymap read failed (%s); reading key by key" % e)
                self.keymap = self.kb.read_keymap_slow(self.layer_count, self.defn.rows, self.defn.cols)
            if not any(c for layer in self.keymap for row in layer for c in row):
                self.hid_log.append("fast read returned an empty keymap; trying key by key")
                try:
                    self.keymap = self.kb.read_keymap_slow(self.layer_count, self.defn.rows, self.defn.cols)
                except core.ViaError as e:
                    self.hid_log.append("key-by-key read failed: %s" % e)
            used = sum(1 for k in self.defn.keys if self.keymap[0][k["row"]][k["col"]])
            self.hid_log.append("layer 0: %d of %d keys have something assigned" % (used, len(self.defn.keys)))
        except core.ViaRefused as e:
            self.hid_log.append("REFUSED while %s: %s" % (step, e))
            self.disconnect()
            self.set_status("Keyboard found, but it refused every VIA request (tried 7 variations). Nothing was changed.")
            messagebox.showwarning(APP_NAME,
                "The keyboard answers, but refuses every VIA request - even after trying several "
                "different message formats. Nothing was read or changed.\n\n"
                "Things that can help:\n"
                "  - Close every browser tab with usevia.app (and the VIA app)\n"
                "  - Unplug the keyboard, wait 5 seconds, plug it back in, then Refresh and Connect\n"
                "  - Try a different USB port, directly on the PC\n\n"
                "If it still refuses, open Help > Diagnostics, Copy all, and send it to whoever "
                "is helping you.")
            return
        except Exception as e:
            self.hid_log.append("FAILED while %s: %r" % (step, e))
            self.disconnect()
            self.set_status("Could not connect (failed while %s): %s" % (step, e))
            if messagebox.askyesno(APP_NAME, "Could not connect - it failed while %s:\n\n%s\n\n"
                                             "Open the diagnostics window? You can copy its text and "
                                             "send it to whoever is helping you." % (step, e)):
                self.show_diagnostics()
            return
        self.connect_btn.config(text="Disconnect")
        self._build_layer_bar()
        self._build_picker()
        self.draw_keyboard()
        self.read_lighting()
        self.set_status("Connected - VIA protocol %d, %d layers. Changes are saved to the keyboard "
                        "as you make them." % (proto, self.layer_count))

    def show_diagnostics(self):
        win = tk.Toplevel(self)
        win.title("Diagnostics")
        win.geometry("820x460")
        txt = tk.Text(win, wrap="none", font=("Consolas", 9))
        txt.pack(fill="both", expand=True)
        body = "\n".join(self.hid_log) or "Nothing yet - press Connect first."
        txt.insert("1.0", "%s\n\nVIA devices found: %d\n\n%s" % (APP_NAME, len(self.devices), body))

        def copy():
            self.clipboard_clear()
            self.clipboard_append(txt.get("1.0", "end"))
            copy_btn.config(text="Copied")
        copy_btn = ttk.Button(win, text="Copy all", command=copy)
        copy_btn.pack(pady=6)

    def disconnect(self):
        if self.kb:
            self.kb.close()
        self.kb = None
        self.keymap = None
        self.connect_btn.config(text="Connect")
        self.draw_keyboard()
        self.set_status("Disconnected.")

    # --------------------------------------------------------- definition
    def pick_definition(self):
        p = filedialog.askopenfilename(title="Choose the Zen65 VIA JSON",
                                       filetypes=[("VIA definition", "*.json"), ("All files", "*.*")])
        if p:
            self.load_definition(p)

    def load_definition(self, path, quiet=False):
        try:
            self.defn = core.Definition.load(path)
        except Exception as e:
            if not quiet:
                self.error("That JSON could not be read", e)
            return
        self.cfg["definition"] = path
        save_config(self.cfg)
        self.def_label.config(text="%s (%dx%d)" % (self.defn.name, self.defn.rows, self.defn.cols))
        self.layout_choice = {}
        self.kc = core.KeycodeSet(self.kb.protocol if self.kb else 12, self.defn.custom_keycodes)
        self._build_options_bar()
        self._build_picker()
        self._build_lighting()
        self.draw_keyboard()
        self.refresh_devices()

    def _apply_layout_bits(self, bits):
        """Decode VIA's packed layout-option bits into per-group choices."""
        groups = self.defn.option_groups()
        offset = 0
        for g, _label, opts in reversed(groups):
            nbits = max(1, (len(opts) - 1).bit_length())
            self.layout_choice[g] = (bits >> offset) & ((1 << nbits) - 1)
            offset += nbits
        self._build_options_bar()

    def _build_options_bar(self):
        for w in self.options_bar.winfo_children():
            w.destroy()
        if not self.defn:
            return
        for g, label, opts in self.defn.option_groups():
            ttk.Label(self.options_bar, text=label + ":").pack(side="left", padx=(8, 2))
            cb = ttk.Combobox(self.options_bar, state="readonly", values=opts, width=14)
            cb.current(min(self.layout_choice.get(g, 0), len(opts) - 1))
            cb.bind("<<ComboboxSelected>>", lambda e, g=g, cb=cb: self._set_option(g, cb.current()))
            cb.pack(side="left")

    def _set_option(self, g, v):
        self.layout_choice[g] = v
        self.draw_keyboard()

    def _build_layer_bar(self):
        for w in self.layer_bar.winfo_children():
            w.destroy()
        fn_layers = set()
        if self.keymap:
            for k in self.defn.keys:
                n = self.kc.name(self.keymap[0][k["row"]][k["col"]])
                if n.startswith(("MO(", "TT(", "LT(")):
                    fn_layers.add(int(n.split("(")[1].split(",")[0].rstrip(")")))
        for l in range(self.layer_count):
            text = "Base" if l == 0 else ("Fn (layer %d)" % l if l in fn_layers else "Layer %d" % l)
            ttk.Radiobutton(self.layer_bar, text=text, value=l, variable=self.layer,
                            command=self.draw_keyboard).pack(side="left", padx=4)

    # ------------------------------------------------------------ drawing
    def draw_keyboard(self):
        c = self.canvas
        c.delete("all")
        if not self.defn:
            c.create_text(20, 40, anchor="w", fill=KEY_TEXT, font=("Segoe UI", 12),
                          text="Load the VIA JSON for your Zen65 (File → Load VIA JSON) and press Connect.")
            return
        keys = self.defn.visible_keys(self.layout_choice)
        if not keys:
            return
        minx = min(k["x"] for k in keys)
        miny = min(k["y"] for k in keys)
        maxx = max(k["x"] + k["w"] for k in keys)
        maxy = max(k["y"] + k["h"] for k in keys)
        width = max(c.winfo_width(), 200)
        unit = min(UNIT, (width - 20) / max(1, maxx - minx))
        c.config(height=int((maxy - miny) * unit + 20))
        ox = (width - (maxx - minx) * unit) / 2
        self._hit = []
        layer = self.layer.get()
        for k in sorted(keys, key=lambda k: (k["y"], k["x"])):
            x0 = ox + (k["x"] - minx) * unit + PAD
            y0 = 10 + (k["y"] - miny) * unit + PAD
            x1 = x0 + k["w"] * unit - 2 * PAD
            y1 = y0 + k["h"] * unit - 2 * PAD
            rc = (k["row"], k["col"])
            code = None
            if self.keymap and layer < len(self.keymap) and k["row"] < self.defn.rows and k["col"] < self.defn.cols:
                code = self.keymap[layer][k["row"]][k["col"]]
            fill = KEY_SEL if rc == self.selected else (KEY_TRNS if code == 1 else KEY)
            tag = "k%d_%d" % rc
            c.create_rectangle(x0, y0, x1, y1, fill=fill, outline="#454a55", width=1, tags=tag)
            text = self.kc.label(code) if code is not None else ""
            fsize = 9 if len(text) <= 6 else 8
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=text, fill=KEY_TEXT,
                          font=("Segoe UI", fsize), width=max(10, x1 - x0 - 4), justify="center", tags=tag)
            c.tag_bind(tag, "<Button-1>", lambda e, rc=rc: self.select(rc))
            self._hit.append(rc)
        empty = bool(self.keymap) and layer == 0 and not any(
            self.keymap[0][k["row"]][k["col"]] for k in keys)
        if not self.keymap or empty:
            cx, cy = width / 2, int((maxy - miny) * unit + 20) / 2
            c.create_rectangle(cx - 250, cy - 26, cx + 250, cy + 26, fill="#111316", outline=KEY_SEL)
            c.create_text(cx, cy, fill=KEY_TEXT, font=("Segoe UI", 12),
                          text="The keyboard sent back an empty keymap - see Help > Diagnostics" if empty
                          else "Not connected - press Connect to read your keyboard")

    def select(self, rc):
        self.selected = rc
        code = None
        if self.keymap:
            code = self.keymap[self.layer.get()][rc[0]][rc[1]]
        if code is None:
            self.sel_label.config(text="Key selected. Connect to the keyboard to see and change what it does.")
        else:
            desc = ""
            ci = code - self.kc.custom_base
            if self.defn and 0 <= ci < len(self.defn.custom_keycodes):
                desc = " - " + self.defn.custom_keycodes[ci].get("title", "")
            self.sel_label.config(text="Layer %d, selected key: %s   (%s%s). Pick a new action below." % (
                self.layer.get(), self.kc.label(code).replace("\n", " "), self.kc.name(code), desc))
        self.draw_keyboard()

    # ------------------------------------------------------------ keymap
    def assign(self, code):
        if not self.kb or not self.keymap:
            messagebox.showinfo(APP_NAME, "Connect to the keyboard first.")
            return
        if not self.selected:
            messagebox.showinfo(APP_NAME, "Click a key on the keyboard picture first.")
            return
        r, col = self.selected
        layer = self.layer.get()
        try:
            self.kb.set_keycode(layer, r, col, code)
        except Exception as e:
            self.error("Could not set the key", e)
            return
        self.keymap[layer][r][col] = code
        self.set_status("Layer %d, key %d,%d → %s" % (layer, r, col, self.kc.name(code)))
        # move on to the next key, like VIA does
        if self.selected in self._hit:
            i = self._hit.index(self.selected)
            self.selected = self._hit[(i + 1) % len(self._hit)]
        self.select(self.selected)

    def assign_typed(self):
        try:
            code = self.kc.parse(self.any_entry.get())
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        self.assign(code)

    def export_keymap(self):
        if not self.keymap:
            messagebox.showinfo(APP_NAME, "Connect to the keyboard first.")
            return
        p = filedialog.asksaveasfilename(defaultextension=".json", initialfile="zen65-keymap.json",
                                         filetypes=[("Keymap backup", "*.json")])
        if not p:
            return
        data = {"name": self.defn.name, "protocol": self.kb.protocol,
                "layers": [[[self.kc.name(c) for c in row] for row in layer] for layer in self.keymap]}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        self.set_status("Keymap saved to " + p)

    def import_keymap(self):
        if not self.keymap:
            messagebox.showinfo(APP_NAME, "Connect to the keyboard first.")
            return
        p = filedialog.askopenfilename(filetypes=[("Keymap backup", "*.json")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            changes = 0
            for l, layer in enumerate(data["layers"][:self.layer_count]):
                for r, row in enumerate(layer[:self.defn.rows]):
                    for c, name in enumerate(row[:self.defn.cols]):
                        code = self.kc.parse(name)
                        if self.keymap[l][r][c] != code:
                            self.kb.set_keycode(l, r, c, code)
                            self.keymap[l][r][c] = code
                            changes += 1
        except Exception as e:
            self.error("Could not restore that keymap", e)
            return
        self.draw_keyboard()
        self.set_status("Restored keymap: %d keys changed." % changes)

    # ----------------------------------------------------------- lighting
    def _build_lighting(self):
        for w in self.light_frame.winfo_children():
            w.destroy()
        self.light_widgets = []
        if not self.defn or not self.defn.controls:
            ttk.Label(self.light_frame, text="This JSON defines no lighting controls. Make sure you "
                                             "loaded the RGB version of the Zen65 JSON.").pack(anchor="w")
            return
        row = 0
        last_section = object()
        for section, ctrl in self.defn.controls:
            if section != last_section and section:
                ttk.Label(self.light_frame, text=section, font=("Segoe UI", 11, "bold")).grid(
                    row=row, column=0, columnspan=3, sticky="w", pady=(10, 4))
                row += 1
            last_section = section
            w = self._make_control(ctrl, row)
            self.light_widgets.append(w)
            row += 1
        self.light_frame.columnconfigure(1, weight=1)
        self._update_show_if()
        if not getattr(self, "_animating", False):
            self._animating = True
            self.after(60, self._animate_preview)

    def _light_state(self):
        """Current brightness/effect/speed/color from the lighting controls."""
        st = {"effect": "solid_color", "hue": 0, "sat": 255, "val": 1.0, "speed": 128}
        for w in self.light_widgets:
            ident = w["id"].lower()
            if w["type"] == "range":
                lo, hi = (w["ctrl"].get("options") or [0, 255])[:2]
                v = w["var"].get()
                if "speed" in ident:
                    st["speed"] = v * 255 / max(1, hi)
                elif "bright" in ident:
                    st["val"] = (v - lo) / max(1, hi - lo)
            elif w["type"] == "dropdown" and "effect" in ident:
                st["effect"] = w["combo"].get() or "solid_color"
            elif w["type"] == "color":
                st["hue"], st["sat"] = w["hue"].get(), w["sat"].get()
        return st

    def _animate_preview(self):
        import random
        import time
        c = self.preview
        if not self.defn or not self.light_widgets:
            self._animating = False
            return
        if self.pages.index(self.pages.select()) == 1:   # only while the tab is visible
            st = self._light_state()
            keys = self.defn.visible_keys(self.layout_choice)
            minx = min(k["x"] for k in keys)
            miny = min(k["y"] for k in keys)
            maxx = max(k["x"] + k["w"] for k in keys)
            maxy = max(k["y"] + k["h"] for k in keys)
            width = max(c.winfo_width(), 300)
            unit = min(40, (width - 20) / (maxx - minx), 210 / (maxy - miny))
            ox = (width - (maxx - minx) * unit) / 2
            t = time.monotonic()
            sig = (width, tuple(sorted(self.layout_choice.items())))
            if getattr(self, "_preview_sig", None) != sig:
                c.delete("all")
                self._preview_items = []
                for k in keys:
                    x0 = ox + (k["x"] - minx) * unit + 2
                    y0 = 10 + (k["y"] - miny) * unit + 2
                    item = c.create_rectangle(x0, y0, x0 + k["w"] * unit - 4, y0 + k["h"] * unit - 4,
                                              outline="#2a2d33", width=1)
                    seed = random.Random(k["row"] * 100 + k["col"]).random()
                    self._preview_items.append((item, (k["x"] - minx + k["w"] / 2) / (maxx - minx),
                                                (k["y"] - miny + 0.5) / (maxy - miny), seed))
                self._preview_sig = sig
            for item, x, y, seed in self._preview_items:
                r, g, b = core.preview_color(st["effect"], x, y, t, st["hue"], st["sat"],
                                             st["val"], st["speed"], seed)
                c.itemconfig(item, fill="#%02x%02x%02x" % (r, g, b))
            eff = st["effect"]
            note = ""
            if "reactive" in eff.lower() or "splash" in eff.lower():
                note = "  (reacts to typing - the preview fakes key presses)"
            self.preview_caption.config(text="Preview: %s, brightness %d%%%s. Colours are approximate." % (
                eff, round(st["val"] * 100), note))
        self.after(60, self._animate_preview)

    def _make_control(self, ctrl, row):
        ident, channel, vid = ctrl["content"][0], int(ctrl["content"][1]), int(ctrl["content"][2])
        t = ctrl["type"]
        lab = ttk.Label(self.light_frame, text=ctrl.get("label", ident), width=22)
        lab.grid(row=row, column=0, sticky="w", pady=3)
        holder = ttk.Frame(self.light_frame)
        holder.grid(row=row, column=1, sticky="ew", pady=3)
        w = {"ctrl": ctrl, "id": ident, "ch": channel, "vid": vid, "type": t,
             "label": lab, "holder": holder, "n": core.control_nbytes(ctrl)}

        if t == "range":
            lo, hi = (ctrl.get("options") or [0, 255])[:2]
            var = tk.IntVar(value=lo)
            s = tk.Scale(holder, from_=lo, to=hi, orient="horizontal", variable=var, showvalue=True,
                         length=360, command=lambda _v, w=w: self._changed(w))
            s.pack(side="left", fill="x", expand=True)
            w["var"] = var
        elif t == "dropdown":
            opts = ctrl.get("options") or []
            labels, values = [], []
            for i, o in enumerate(opts):
                if isinstance(o, list):
                    labels.append(core.pretty(o[0]))
                    values.append(int(o[1]))
                else:
                    labels.append(str(o))
                    values.append(i)
            cb = ttk.Combobox(holder, state="readonly", values=labels, width=30)
            cb.pack(side="left")
            cb.bind("<<ComboboxSelected>>", lambda e, w=w: self._changed(w))
            w.update(combo=cb, values=values)
        elif t == "toggle":
            opts = ctrl.get("options") or [0, 1]
            var = tk.BooleanVar()
            ttk.Checkbutton(holder, variable=var, command=lambda w=w: self._changed(w)).pack(side="left")
            w.update(var=var, values=[int(opts[0]), int(opts[1])])
        elif t == "color":
            hue, sat = tk.IntVar(), tk.IntVar()
            sw = tk.Label(holder, width=4, bg="#ff0000", relief="groove")
            sw.pack(side="left", padx=(0, 8))
            ttk.Button(holder, text="Pick…", command=lambda w=w: self._pick_color(w)).pack(side="left")
            ttk.Label(holder, text="  Hue").pack(side="left")
            tk.Scale(holder, from_=0, to=255, orient="horizontal", variable=hue, length=180,
                     command=lambda _v, w=w: self._changed(w)).pack(side="left")
            ttk.Label(holder, text="  Saturation").pack(side="left")
            tk.Scale(holder, from_=0, to=255, orient="horizontal", variable=sat, length=180,
                     command=lambda _v, w=w: self._changed(w)).pack(side="left")
            w.update(hue=hue, sat=sat, swatch=sw)
        else:
            ttk.Label(holder, text="(%s controls are not supported yet)" % t).pack(side="left")
        return w

    def _pick_color(self, w):
        rgb, _hex = colorchooser.askcolor(title="Lighting color")
        if not rgb:
            return
        h, s, _v = colorsys.rgb_to_hsv(*(x / 255 for x in rgb))
        w["hue"].set(round(h * 255))
        w["sat"].set(round(s * 255))
        self._changed(w)

    def _widget_bytes(self, w):
        t = w["type"]
        if t == "range":
            v = int(w["var"].get())
            return [v >> 8, v & 0xFF] if w["n"] == 2 else [v & 0xFF]
        if t == "dropdown":
            i = w["combo"].current()
            return [w["values"][i] if i >= 0 else 0]
        if t == "toggle":
            return [w["values"][1] if w["var"].get() else w["values"][0]]
        if t == "color":
            return [int(w["hue"].get()), int(w["sat"].get())]
        return None

    def _show_widget_bytes(self, w, data):
        t = w["type"]
        if t == "range":
            w["var"].set((data[0] << 8 | data[1]) if w["n"] == 2 else data[0])
        elif t == "dropdown":
            if data[0] in w["values"]:
                w["combo"].current(w["values"].index(data[0]))
            else:
                w["combo"].set("Effect %d" % data[0])
        elif t == "toggle":
            w["var"].set(data[0] == w["values"][1])
        elif t == "color":
            w["hue"].set(data[0])
            w["sat"].set(data[1])
        if t == "color":
            self._update_swatch(w)
        self.light_values[w["id"]] = data[0] if w["n"] == 1 else (data[0] << 8 | data[1])
        w["last"] = list(data)

    def _update_swatch(self, w):
        r, g, b = colorsys.hsv_to_rgb(w["hue"].get() / 255, w["sat"].get() / 255, 1)
        w["swatch"].config(bg="#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255)))

    def _changed(self, w):
        data = self._widget_bytes(w)
        if data is None:
            return
        if w["type"] == "color":
            self._update_swatch(w)
        self.light_values[w["id"]] = data[0] if w["n"] == 1 else (data[0] << 8 | data[1])
        self._update_show_if()
        if self._loading or not self.kb:
            return
        # debounce: sliders fire many events while dragging
        key = (w["ch"], w["vid"])
        if key in self._pending:
            self.after_cancel(self._pending[key])
        self._pending[key] = self.after(60, lambda: self._send(w))

    _loading = False

    def _send(self, w):
        self._pending.pop((w["ch"], w["vid"]), None)
        if not self.kb:
            return
        data = self._widget_bytes(w)
        if "last" not in w or list(data) == w["last"]:
            return      # never read from the keyboard, or nothing actually changed
        try:
            self.kb.set_value(w["ch"], w["vid"], data)
            w["last"] = list(data)
        except Exception as e:
            self.set_status("Lighting change failed: %s" % e)
            return
        self.light_note.config(text="Unsaved changes - they apply now, press Save to keep them after unplugging.")
        if hasattr(self, "_autosave"):
            self.after_cancel(self._autosave)
        self._autosave = self.after(1500, self.save_lighting)

    def _update_show_if(self):
        for w in self.light_widgets:
            show = core.eval_show_if(w["ctrl"].get("showIf"), self.light_values)
            for part in (w["label"], w["holder"]):
                if show:
                    part.grid()
                else:
                    part.grid_remove()

    def read_lighting(self):
        if not self.kb:
            return
        self._loading = True
        failed = 0
        try:
            for w in self.light_widgets:
                if w["type"] not in ("range", "dropdown", "toggle", "color"):
                    continue
                try:
                    data = self.kb.get_value(w["ch"], w["vid"], w["n"])
                    self._show_widget_bytes(w, data)
                except Exception:
                    failed += 1
        finally:
            # Scale callbacks fire a moment later; keep ignoring them until then.
            self.after(200, lambda: setattr(self, "_loading", False))
        self._update_show_if()
        self.light_note.config(text="Could not read %d setting(s)." % failed if failed else "")

    def save_lighting(self):
        if not self.kb:
            return
        if hasattr(self, "_autosave"):
            self.after_cancel(self._autosave)
            del self._autosave
        channels = sorted({w["ch"] for w in self.light_widgets})
        try:
            for ch in channels:
                self.kb.save_values(ch)
        except Exception as e:
            self.set_status("Saving lighting failed: %s" % e)
            return
        self.light_note.config(text="Saved to the keyboard.")


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
