"""
Core logic for the Zen65 configurator: VIA raw-HID protocol, keycodes,
VIA-definition (JSON) parsing and KLE layout parsing.
No GUI code in here, so it can be tested on its own.
"""
import ast
import json
import re

# ---------------------------------------------------------------------------
# VIA raw HID protocol
# ---------------------------------------------------------------------------
VIA_USAGE_PAGE = 0xFF60
VIA_USAGE = 0x61
REPORT_SIZE = 32

CMD_GET_PROTOCOL_VERSION = 0x01
CMD_GET_KEYBOARD_VALUE = 0x02
CMD_GET_KEYCODE = 0x04
CMD_SET_KEYCODE = 0x05
CMD_CUSTOM_SET_VALUE = 0x07   # "lighting_set_value" before protocol 12
CMD_CUSTOM_GET_VALUE = 0x08
CMD_CUSTOM_SAVE = 0x09
CMD_GET_LAYER_COUNT = 0x11
CMD_GET_BUFFER = 0x12
CMD_UNHANDLED = 0xFF

KB_VALUE_LAYOUT_OPTIONS = 0x02


class ViaError(Exception):
    pass


class ViaRefused(ViaError):
    """The keyboard answered, but refused to carry out VIA commands."""


def list_via_devices():
    """Return hidapi device-info dicts for every VIA raw-HID interface."""
    import hid  # imported lazily so the core can be tested without hidapi
    out = []
    for d in hid.enumerate():
        if d.get("usage_page") == VIA_USAGE_PAGE and d.get("usage") == VIA_USAGE:
            out.append(d)
    return out


class HidTransport:
    """Thin wrapper around a hidapi device. Keeps a log of every exchange."""

    def __init__(self, path, log=None):
        import hid
        self.log = log if log is not None else []
        self.dev = hid.device()
        self.dev.open_path(path)
        self._note("opened %r" % (path,))
        # throw away anything the keyboard sent before we connected
        try:
            self.dev.set_nonblocking(1)
            for _ in range(50):
                if not self.dev.read(64):
                    break
            self.dev.set_nonblocking(0)
        except Exception:
            pass

    def _note(self, line):
        self.log.append(line)
        del self.log[:-400]

    ack_mode = False   # keyboard sends an acknowledgement before each real reply
    shift = 0          # extra zero bytes in front of the command (framing variant)
    full64 = False     # send the full 64-byte report explicitly

    @staticmethod
    def _is_refusal(resp, pkt):
        """Seen on the Zen65: a command echoed back unchanged except one status byte
        (0x0F at byte 7). Only used on the protocol-version request, whose real
        reply always changes bytes 1-2."""
        diff = [i for i in range(REPORT_SIZE) if resp[i] != pkt[i]]
        return resp[:3] == pkt[:3] and len(diff) <= 1

    def _read(self, timeout_ms):
        resp = self.dev.read(129, timeout_ms)
        if not resp:
            return None
        resp = bytes(resp)
        self._note("<- %s" % resp.hex(" "))
        return resp

    def transfer(self, data, probe=False):
        pkt = bytes(data) + bytes(REPORT_SIZE - len(data))
        wire = bytes(self.shift) + pkt
        wire = wire + bytes((64 if self.full64 else REPORT_SIZE) - len(wire)) if len(wire) < (64 if self.full64 else REPORT_SIZE) else wire
        n = self.dev.write(b"\x00" + wire)  # leading 0 = report id; Windows pads to the report size
        self._note("-> %s  (write returned %s%s)" % (pkt.hex(" "), n,
                   ", framing shift=%d full64=%s" % (self.shift, self.full64) if (self.shift or self.full64) else ""))
        if n is not None and n < 0:
            raise ViaError("Windows refused to send to the keyboard (write returned %s). "
                           "Try another USB port/cable, and make sure VIA isn't open." % n)
        refused = None
        skip_ack = self.ack_mode
        for _ in range(10):
            resp = self._read(500 if refused else 1000)
            if resp is None:
                break
            if self.shift and resp[:self.shift] == bytes(self.shift) and len(resp) > self.shift \
                    and resp[self.shift] == pkt[0]:
                resp = resp[self.shift:]
            elif resp[0] == 0 and len(resp) > 1 and resp[1] == pkt[0] and resp[0] != pkt[0]:
                resp = resp[1:]          # report id included in the reply
            resp = resp + bytes(max(0, REPORT_SIZE - len(resp)))
            if resp[0] == CMD_UNHANDLED:
                return resp
            if resp[0] != pkt[0]:
                self._note("   (ignored: not a reply to this command)")
                continue
            if skip_ack:
                skip_ack = False
                continue
            if probe and self._is_refusal(resp, pkt):
                if refused is None:
                    self._note("   (looks like a refusal or acknowledgement - waiting for a real reply)")
                refused = resp
                continue
            if refused is not None:
                self._note("   (real reply arrived after an acknowledgement; expecting that from now on)")
                self.ack_mode = True
            return resp
        if refused is not None:
            st = max(refused[3:REPORT_SIZE])
            raise ViaRefused("The keyboard refused VIA commands (it echoed the request back with "
                             "status byte 0x%02X)." % st)
        self._note("   (no reply)")
        raise ViaError("No reply from keyboard (command 0x%02X)" % pkt[0])

    def probe_framings(self):
        """Try read-only 'get protocol version' requests in several framings.
        Returns the protocol version of the first framing that gets a real answer
        (and keeps that framing), or None."""
        import time
        tries = [("standard, after a pause", 0, False, 1.0),
                 ("full 64-byte report", 0, True, 0.2),
                 ("shifted by 1 byte", 1, False, 0.2),
                 ("shifted by 1 byte, 64-byte report", 1, True, 0.2),
                 ("shifted by 2 bytes", 2, False, 0.2),
                 ("standard, sent twice", 0, False, 0.2)]
        for name, shift, full64, pause in tries:
            self._note("== trying framing: %s" % name)
            self.shift, self.full64 = shift, full64
            time.sleep(pause)
            try:
                if name.endswith("twice"):
                    try:
                        self.transfer(bytes([CMD_GET_PROTOCOL_VERSION]), probe=True)
                    except ViaError:
                        pass
                r = self.transfer(bytes([CMD_GET_PROTOCOL_VERSION]), probe=True)
                v = (r[1] << 8) | r[2]
                if 1 <= v <= 64:
                    self._note("== framing '%s' works: protocol %d" % (name, v))
                    return v
            except ViaError as e:
                self._note("   %s" % e)
        self.shift, self.full64 = 0, False
        return None

    def close(self):
        try:
            self.dev.close()
        except Exception:
            pass


class ViaKeyboard:
    def __init__(self, transport):
        self.t = transport
        self.protocol = 0

    def cmd(self, *data, probe=False):
        resp = self.t.transfer(bytes(data), probe=probe) if probe else self.t.transfer(bytes(data))
        if resp[0] == CMD_UNHANDLED:
            raise ViaError("Keyboard does not support command 0x%02X" % data[0])
        return resp

    # --- info -------------------------------------------------------------
    def get_protocol_version(self):
        try:
            r = self.cmd(CMD_GET_PROTOCOL_VERSION, probe=True)
            self.protocol = (r[1] << 8) | r[2]
            if self.protocol == 0:
                raise ViaRefused("The keyboard reported VIA protocol version 0.")
        except ViaRefused:
            v = self.t.probe_framings() if hasattr(self.t, "probe_framings") else None
            if v is None:
                raise
            self.protocol = v
        return self.protocol

    def get_layer_count(self):
        return self.cmd(CMD_GET_LAYER_COUNT)[1]

    def get_layout_options(self):
        r = self.cmd(CMD_GET_KEYBOARD_VALUE, KB_VALUE_LAYOUT_OPTIONS)
        return int.from_bytes(r[2:6], "big")

    # --- keymap -----------------------------------------------------------
    def read_keymap(self, layers, rows, cols, progress=None):
        """Return keymap[layer][row][col] as ints."""
        total = layers * rows * cols * 2
        buf = bytearray()
        off = 0
        while off < total:
            size = min(28, total - off)
            r = self.cmd(CMD_GET_BUFFER, off >> 8, off & 0xFF, size)
            buf += r[4:4 + size]
            off += size
            if progress:
                progress(off / total)
        km = []
        i = 0
        for _l in range(layers):
            layer = []
            for _r in range(rows):
                row = []
                for _c in range(cols):
                    row.append((buf[i] << 8) | buf[i + 1])
                    i += 2
                layer.append(row)
            km.append(layer)
        return km

    def read_keymap_slow(self, layers, rows, cols, progress=None):
        """Key-by-key read, for firmwares without the buffer command."""
        km = []
        for l in range(layers):
            layer = []
            for r in range(rows):
                row = []
                for c in range(cols):
                    resp = self.cmd(CMD_GET_KEYCODE, l, r, c)
                    row.append((resp[4] << 8) | resp[5])
                layer.append(row)
            km.append(layer)
            if progress:
                progress((l + 1) / layers)
        return km

    def set_keycode(self, layer, row, col, code):
        self.cmd(CMD_SET_KEYCODE, layer, row, col, (code >> 8) & 0xFF, code & 0xFF)

    # --- lighting / custom values ----------------------------------------
    def get_value(self, channel, value_id, nbytes):
        if self.protocol >= 12:
            r = self.cmd(CMD_CUSTOM_GET_VALUE, channel, value_id)
            return list(r[3:3 + nbytes])
        r = self.cmd(CMD_CUSTOM_GET_VALUE, value_id)
        return list(r[2:2 + nbytes])

    def set_value(self, channel, value_id, data):
        if self.protocol >= 12:
            self.cmd(CMD_CUSTOM_SET_VALUE, channel, value_id, *data)
        else:
            self.cmd(CMD_CUSTOM_SET_VALUE, value_id, *data)

    def save_values(self, channel):
        if self.protocol >= 12:
            self.cmd(CMD_CUSTOM_SAVE, channel)
        else:
            self.cmd(CMD_CUSTOM_SAVE)

    def close(self):
        self.t.close()


# ---------------------------------------------------------------------------
# Keycodes
# ---------------------------------------------------------------------------
BASIC = {
    0x00: "KC_NO", 0x01: "KC_TRNS",
    0x28: "KC_ENT", 0x29: "KC_ESC", 0x2A: "KC_BSPC", 0x2B: "KC_TAB", 0x2C: "KC_SPC",
    0x2D: "KC_MINS", 0x2E: "KC_EQL", 0x2F: "KC_LBRC", 0x30: "KC_RBRC", 0x31: "KC_BSLS",
    0x32: "KC_NUHS", 0x33: "KC_SCLN", 0x34: "KC_QUOT", 0x35: "KC_GRV", 0x36: "KC_COMM",
    0x37: "KC_DOT", 0x38: "KC_SLSH", 0x39: "KC_CAPS",
    0x46: "KC_PSCR", 0x47: "KC_SCRL", 0x48: "KC_PAUS", 0x49: "KC_INS", 0x4A: "KC_HOME",
    0x4B: "KC_PGUP", 0x4C: "KC_DEL", 0x4D: "KC_END", 0x4E: "KC_PGDN", 0x4F: "KC_RGHT",
    0x50: "KC_LEFT", 0x51: "KC_DOWN", 0x52: "KC_UP", 0x53: "KC_NUM", 0x54: "KC_PSLS",
    0x55: "KC_PAST", 0x56: "KC_PMNS", 0x57: "KC_PPLS", 0x58: "KC_PENT", 0x62: "KC_P0",
    0x63: "KC_PDOT", 0x64: "KC_NUBS", 0x65: "KC_APP",
    0xA5: "KC_PWR", 0xA6: "KC_SLEP", 0xA7: "KC_WAKE", 0xA8: "KC_MUTE", 0xA9: "KC_VOLU",
    0xAA: "KC_VOLD", 0xAB: "KC_MNXT", 0xAC: "KC_MPRV", 0xAD: "KC_MSTP", 0xAE: "KC_MPLY",
    0xAF: "KC_MSEL", 0xB0: "KC_EJCT", 0xB1: "KC_MAIL", 0xB2: "KC_CALC", 0xB3: "KC_MYCM",
    0xB4: "KC_WSCH", 0xB5: "KC_WHOM", 0xB6: "KC_WBAK", 0xB7: "KC_WFWD", 0xB8: "KC_WSTP",
    0xB9: "KC_WREF", 0xBA: "KC_WFAV", 0xBB: "KC_MFFD", 0xBC: "KC_MRWD", 0xBD: "KC_BRIU",
    0xBE: "KC_BRID",
    0xE0: "KC_LCTL", 0xE1: "KC_LSFT", 0xE2: "KC_LALT", 0xE3: "KC_LGUI",
    0xE4: "KC_RCTL", 0xE5: "KC_RSFT", 0xE6: "KC_RALT", 0xE7: "KC_RGUI",
}
for _i, _c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    BASIC[0x04 + _i] = "KC_" + _c
for _i, _c in enumerate("1234567890"):
    BASIC[0x1E + _i] = "KC_" + _c
for _i in range(12):
    BASIC[0x3A + _i] = "KC_F%d" % (_i + 1)
    BASIC[0x68 + _i] = "KC_F%d" % (_i + 13)
for _i in range(9):
    BASIC[0x59 + _i] = "KC_P%d" % (_i + 1)

# Short labels drawn on the keys
LABELS = {
    "KC_NO": "–", "KC_TRNS": "▽", "KC_ENT": "Enter", "KC_ESC": "Esc", "KC_BSPC": "Bksp",
    "KC_TAB": "Tab", "KC_SPC": "Space", "KC_MINS": "-", "KC_EQL": "=", "KC_LBRC": "[",
    "KC_RBRC": "]", "KC_BSLS": "\\", "KC_NUHS": "#", "KC_SCLN": ";", "KC_QUOT": "'",
    "KC_GRV": "`", "KC_COMM": ",", "KC_DOT": ".", "KC_SLSH": "/", "KC_CAPS": "Caps",
    "KC_PSCR": "PrtSc", "KC_SCRL": "ScrLk", "KC_PAUS": "Pause", "KC_INS": "Ins",
    "KC_HOME": "Home", "KC_PGUP": "PgUp", "KC_DEL": "Del", "KC_END": "End",
    "KC_PGDN": "PgDn", "KC_RGHT": "→", "KC_LEFT": "←", "KC_DOWN": "↓", "KC_UP": "↑",
    "KC_NUBS": "ISO \\", "KC_APP": "Menu", "KC_MUTE": "Mute", "KC_VOLU": "Vol+",
    "KC_VOLD": "Vol-", "KC_MNXT": "Next", "KC_MPRV": "Prev", "KC_MSTP": "Stop",
    "KC_MPLY": "Play", "KC_CALC": "Calc", "KC_MYCM": "MyPC", "KC_BRIU": "Bri+",
    "KC_BRID": "Bri-", "KC_LCTL": "LCtrl", "KC_LSFT": "LShift", "KC_LALT": "LAlt",
    "KC_LGUI": "LWin", "KC_RCTL": "RCtrl", "KC_RSFT": "RShift", "KC_RALT": "RAlt",
    "KC_RGUI": "RWin",
}

MOD_BITS = {"LCTL": 0x01, "LSFT": 0x02, "LALT": 0x04, "LGUI": 0x08,
            "RCTL": 0x11, "RSFT": 0x12, "RALT": 0x14, "RGUI": 0x18}

LIGHT_KEYS = ["TOG", "MOD", "RMOD", "HUI", "HUD", "SAI", "SAD", "VAI", "VAD", "SPI", "SPD"]
LIGHT_LABELS = {"TOG": "RGB On/Off", "MOD": "Effect +", "RMOD": "Effect -",
                "HUI": "Hue +", "HUD": "Hue -", "SAI": "Sat +", "SAD": "Sat -",
                "VAI": "Bright +", "VAD": "Bright -", "SPI": "Speed +", "SPD": "Speed -"}
RM_NAMES = ["TOGG", "NEXT", "PREV", "HUEU", "HUED", "SATU", "SATD", "VALU", "VALD", "SPDU", "SPDD"]


class KeycodeSet:
    """Keycode ranges differ between VIA protocol <12 (old QMK) and >=12."""

    def __init__(self, protocol, custom_keycodes=None):
        self.v12 = protocol >= 12
        if self.v12:
            self.mod_tap, self.layer_tap = 0x2000, 0x4000
            self.layer = {"TO": 0x5200, "MO": 0x5220, "DF": 0x5240, "TG": 0x5260,
                          "OSL": 0x5280, "TT": 0x52C0}
            self.boot, self.eeclr = 0x7C00, 0x7C03
            self.rgb_base, self.rm_base = 0x7820, 0x7840
            self.macro_base, self.custom_base = 0x7700, 0x7E00
        else:
            self.mod_tap, self.layer_tap = 0x6000, 0x4000
            self.layer = {"TO": 0x5010, "MO": 0x5100, "DF": 0x5200, "TG": 0x5300,
                          "OSL": 0x5400, "TT": 0x5800}
            self.boot, self.eeclr = 0x5C00, 0x5CDF
            self.rgb_base, self.rm_base = 0x5CC2, None
            self.macro_base, self.custom_base = 0x5F12, 0x5F80
        self.custom = list(custom_keycodes or [])

    # --- code -> name -----------------------------------------------------
    def name(self, code):
        if code in BASIC:
            return BASIC[code]
        if code < 0x2000 and code & 0x1F00:
            mods = (code >> 8) & 0x1F
            inner = self.name(code & 0xFF)
            side = "R" if mods & 0x10 else "L"
            out = inner
            for m, bit in (("GUI", 8), ("ALT", 4), ("SFT", 2), ("CTL", 1)):
                if mods & bit:
                    out = "%s%s(%s)" % (side, m, out)
            return out
        for k, base in self.layer.items():
            if base <= code < base + 16 and (k != "TO" or self.v12 or code < 0x5020):
                return "%s(%d)" % (k, code - base)
        if self.layer_tap <= code < self.layer_tap + 0x1000:
            return "LT(%d,%s)" % ((code >> 8) & 0xF, self.name(code & 0xFF))
        if self.mod_tap <= code < self.mod_tap + 0x2000:
            mods = (code >> 8) & 0x1F
            mn = next((m for m, b in MOD_BITS.items() if b == mods), "0x%02X" % mods)
            return "MT(%s,%s)" % (mn, self.name(code & 0xFF))
        if code == self.boot:
            return "QK_BOOT"
        if code == self.eeclr:
            return "EE_CLR"
        if self.rgb_base <= code < self.rgb_base + 11:
            return "RGB_" + LIGHT_KEYS[code - self.rgb_base]
        if self.rm_base and self.rm_base <= code < self.rm_base + 11:
            return "RM_" + RM_NAMES[code - self.rm_base]
        if self.macro_base <= code < self.macro_base + 16:
            return "MACRO%02d" % (code - self.macro_base)
        if self.custom_base <= code < self.custom_base + 64:
            i = code - self.custom_base
            if i < len(self.custom):
                return self.custom[i].get("name") or "CUSTOM(%d)" % i
            return "CUSTOM(%d)" % i
        return "0x%04X" % code

    def label(self, code):
        n = self.name(code)
        if n in LABELS:
            return LABELS[n]
        if n.startswith("KC_"):
            return n[3:]
        if n.startswith("RGB_"):
            return LIGHT_LABELS.get(n[4:], n)
        if n.startswith("RM_"):
            i = RM_NAMES.index(n[3:])
            return LIGHT_LABELS[LIGHT_KEYS[i]]
        if self.custom_base <= code < self.custom_base + 64:
            i = code - self.custom_base
            if i < len(self.custom):
                c = self.custom[i]
                return (c.get("name") or c.get("shortName") or n).replace("\\n", "\n")
        if code < 0x2000 and code & 0x1F00:
            mods = (code >> 8) & 0x1F
            parts = [nm for nm, bit in (("Ctrl", 1), ("Shift", 2), ("Alt", 4), ("Win", 8)) if mods & bit]
            return "+".join(parts + [self.label(code & 0xFF)])
        m = re.fullmatch(r"(TO|MO|DF|TG|OSL|TT)\((\d+)\)", n)
        if m:
            how = {"MO": "hold", "TG": "toggle", "TO": "switch", "DF": "default",
                   "OSL": "one-shot", "TT": "tap-tog"}[m.group(1)]
            return "Layer %s\n(%s)" % (m.group(2), how)
        if n.startswith("LT("):
            return "%s\n/ hold L%d" % (self.label(code & 0xFF), (code >> 8) & 0xF)
        if n.startswith("MT("):
            mods = (code >> 8) & 0x1F
            mn = "+".join(nm for nm, bit in (("Ctrl", 1), ("Shift", 2), ("Alt", 4), ("Win", 8)) if mods & bit)
            return "%s\n/ hold %s" % (self.label(code & 0xFF), mn)
        if n == "QK_BOOT":
            return "Boot-\nloader"
        if n == "EE_CLR":
            return "Reset\nsettings"
        if n.startswith("MACRO"):
            return "Macro %d" % int(n[5:])
        if n.startswith("CUSTOM("):
            return "Custom\n%s" % n[7:-1]
        if n.startswith("0x"):
            return "?\n" + n
        return n

    # --- name -> code -----------------------------------------------------
    def parse(self, text):
        t = text.strip().upper().replace(" ", "")
        if not t:
            raise ValueError("empty keycode")
        if re.fullmatch(r"0X[0-9A-F]{1,4}", t):
            return int(t, 16)
        if not t.startswith(("KC_", "RGB_", "RM_", "QK_", "EE_", "MACRO", "CUSTOM")) and "(" not in t:
            if "KC_" + t in BASIC.values():
                t = "KC_" + t
        for code, n in BASIC.items():
            if n == t:
                return code
        aliases = {"KC_TRANSPARENT": 0x01, "_______": 0x01, "XXXXXXX": 0x00,
                   "RESET": self.boot, "QK_BOOTLOADER": self.boot}
        if t in aliases:
            return aliases[t]
        if t == "QK_BOOT":
            return self.boot
        if t == "EE_CLR":
            return self.eeclr
        if t.startswith("RGB_") and t[4:] in LIGHT_KEYS:
            return self.rgb_base + LIGHT_KEYS.index(t[4:])
        if t.startswith("RM_") and self.rm_base and t[3:] in RM_NAMES:
            return self.rm_base + RM_NAMES.index(t[3:])
        m = re.fullmatch(r"MACRO(\d+)", t)
        if m:
            return self.macro_base + int(m.group(1))
        m = re.fullmatch(r"CUSTOM\((\d+)\)", t)
        if m:
            return self.custom_base + int(m.group(1))
        for i, c in enumerate(self.custom):
            if (c.get("name") or "").upper() == t:
                return self.custom_base + i
        m = re.fullmatch(r"(TO|MO|DF|TG|OSL|TT)\((\d+)\)", t)
        if m:
            return self.layer[m.group(1)] + int(m.group(2))
        m = re.fullmatch(r"LT\((\d+),(.+)\)", t)
        if m:
            return self.layer_tap | (int(m.group(1)) & 0xF) << 8 | self.parse(m.group(2))
        m = re.fullmatch(r"MT\((\w+),(.+)\)", t)
        if m and m.group(1).replace("MOD_", "") in MOD_BITS:
            bits = MOD_BITS[m.group(1).replace("MOD_", "")]
            return self.mod_tap | bits << 8 | self.parse(m.group(2))
        m = re.fullmatch(r"(LCTL|LSFT|LALT|LGUI|RCTL|RSFT|RALT|RGUI)\((.+)\)", t)
        if m:
            inner = self.parse(m.group(2))
            if inner > 0xFF:
                inner_mods = (inner >> 8) & 0x1F
                return (MOD_BITS[m.group(1)] | inner_mods) << 8 | (inner & 0xFF)
            return MOD_BITS[m.group(1)] << 8 | inner
        raise ValueError("Unknown keycode: %s" % text)


# Picker categories: (tab title, list of keycode names). Layer/RGB/custom
# tabs are filled in at runtime from the KeycodeSet and the definition.
PICKER_BASIC = (
    ["KC_ESC"] + ["KC_F%d" % i for i in range(1, 13)] +
    ["KC_GRV"] + ["KC_%d" % i for i in list(range(1, 10)) + [0]] +
    ["KC_MINS", "KC_EQL", "KC_BSPC", "KC_TAB"] + ["KC_" + c for c in "QWERTYUIOP"] +
    ["KC_LBRC", "KC_RBRC", "KC_BSLS", "KC_CAPS"] + ["KC_" + c for c in "ASDFGHJKL"] +
    ["KC_SCLN", "KC_QUOT", "KC_ENT", "KC_LSFT"] + ["KC_" + c for c in "ZXCVBNM"] +
    ["KC_COMM", "KC_DOT", "KC_SLSH", "KC_RSFT", "KC_LCTL", "KC_LGUI", "KC_LALT",
     "KC_SPC", "KC_RALT", "KC_RGUI", "KC_APP", "KC_RCTL", "KC_PSCR", "KC_DEL", "KC_NO", "KC_TRNS"]
)
PICKER_NAV = ["KC_INS", "KC_HOME", "KC_PGUP", "KC_DEL", "KC_END", "KC_PGDN", "KC_UP",
              "KC_LEFT", "KC_DOWN", "KC_RGHT", "KC_PSCR", "KC_SCRL", "KC_PAUS", "KC_NUBS",
              "KC_NUHS"] + ["KC_F%d" % i for i in range(13, 25)]
PICKER_MEDIA = ["KC_MUTE", "KC_VOLD", "KC_VOLU", "KC_MPRV", "KC_MPLY", "KC_MNXT", "KC_MSTP",
                "KC_BRID", "KC_BRIU", "KC_CALC", "KC_MYCM", "KC_MAIL", "KC_WSCH", "KC_WHOM",
                "KC_WBAK", "KC_WFWD", "KC_WREF", "KC_PWR", "KC_SLEP", "KC_WAKE"]
PICKER_NUMPAD = ["KC_NUM", "KC_PSLS", "KC_PAST", "KC_PMNS", "KC_PPLS", "KC_PENT"] + \
                ["KC_P%d" % i for i in range(10)] + ["KC_PDOT"]


# ---------------------------------------------------------------------------
# Lighting menus (VIA "menus" definitions)
# ---------------------------------------------------------------------------
RGB_MATRIX_EFFECTS = [
    "All Off", "Solid Color", "Alphas Mods", "Gradient Up/Down", "Gradient Left/Right",
    "Breathing", "Band Sat.", "Band Val.", "Pinwheel Sat.", "Pinwheel Val.", "Spiral Sat.",
    "Spiral Val.", "Cycle All", "Cycle Left/Right", "Cycle Up/Down",
    "Rainbow Moving Chevron", "Cycle Out/In", "Cycle Out/In Dual", "Cycle Pinwheel",
    "Cycle Spiral", "Dual Beacon", "Rainbow Beacon", "Rainbow Pinwheels", "Raindrops",
    "Jellybean Raindrops", "Hue Breathing", "Hue Pendulum", "Hue Wave", "Pixel Rain",
    "Pixel Flow", "Pixel Fractal", "Typing Heatmap", "Digital Rain",
    "Solid Reactive Simple", "Solid Reactive", "Solid Reactive Wide",
    "Solid Reactive Multi Wide", "Solid Reactive Cross", "Solid Reactive Multi Cross",
    "Solid Reactive Nexus", "Solid Reactive Multi Nexus", "Splash", "Multi Splash",
    "Solid Splash", "Solid Multi Splash",
]
RGBLIGHT_EFFECTS = [
    "All Off", "Solid Color", "Breathing 1", "Breathing 2", "Breathing 3", "Breathing 4",
    "Rainbow Mood 1", "Rainbow Mood 2", "Rainbow Mood 3", "Rainbow Swirl 1",
    "Rainbow Swirl 2", "Rainbow Swirl 3", "Rainbow Swirl 4", "Rainbow Swirl 5",
    "Rainbow Swirl 6", "Snake 1", "Snake 2", "Snake 3", "Snake 4", "Snake 5", "Snake 6",
    "Knight 1", "Knight 2", "Knight 3", "Christmas", "Gradient 1", "Gradient 2",
    "Gradient 3", "Gradient 4", "Gradient 5", "Gradient 6", "Gradient 7", "Gradient 8",
    "Gradient 9", "Gradient 10", "RGB Test", "Alternating", "Twinkle 1", "Twinkle 2",
    "Twinkle 3", "Twinkle 4", "Twinkle 5", "Twinkle 6",
]


def _builtin_menu(name, has_rgb=True):
    """Expand VIA's built-in menu names into explicit control lists."""
    if name in ("qmk_rgb_matrix", "qmk_rgblight"):
        ch = 3 if name == "qmk_rgb_matrix" else 2
        pre = "id_qmk_rgb_matrix" if ch == 3 else "id_qmk_rgblight"
        effects = RGB_MATRIX_EFFECTS if ch == 3 else RGBLIGHT_EFFECTS
        return {"label": "Lighting", "content": [
            {"label": "Brightness", "type": "range", "options": [0, 255],
             "content": [pre + "_brightness", ch, 1]},
            {"label": "Effect", "type": "dropdown", "options": effects,
             "content": [pre + "_effect", ch, 2]},
            {"label": "Effect speed", "type": "range", "options": [0, 255],
             "content": [pre + "_effect_speed", ch, 3]},
            {"label": "Color", "type": "color", "content": [pre + "_color", ch, 4]},
        ]}
    if name == "qmk_backlight":
        return {"label": "Backlight", "content": [
            {"label": "Brightness", "type": "range", "options": [0, 255],
             "content": ["id_qmk_backlight_brightness", 1, 1]},
            {"label": "Breathing", "type": "toggle",
             "content": ["id_qmk_backlight_effect", 1, 2]},
        ]}
    return None


def collect_controls(menus):
    """Flatten a VIA 'menus' list into (section_label, control) pairs."""
    out = []

    def walk(node, section):
        if isinstance(node, str):
            b = _builtin_menu(node)
            if b:
                walk(b, b["label"])
            return
        if isinstance(node, list):
            for n in node:
                walk(n, section)
            return
        if not isinstance(node, dict):
            return
        if "type" in node and isinstance(node.get("content"), list) and \
                len(node["content"]) >= 3 and isinstance(node["content"][0], str):
            out.append((section, node))
            return
        walk(node.get("content", []), node.get("label", section))

    walk(menus or [], None)
    return out


def control_nbytes(ctrl):
    t = ctrl["type"]
    if t == "color":
        return 2
    if t == "range":
        opts = ctrl.get("options") or [0, 255]
        return 2 if max(opts) > 255 else 1
    return 1


def eval_show_if(expr, values):
    """Evaluate a VIA showIf expression like '{id_x} != 0 && {id_y} == 1'."""
    if not expr:
        return True
    s = re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), 0)), expr)
    s = s.replace("&&", " and ").replace("||", " or ")
    s = re.sub(r"(?<![=!<>])!(?!=)", " not ", s)
    try:
        tree = ast.parse(s, mode="eval")
        allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not,
                   ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
                   ast.Constant, ast.In, ast.NotIn, ast.List, ast.Tuple, ast.Load)
        for n in ast.walk(tree):
            if not isinstance(n, allowed):
                return True
        return bool(eval(compile(tree, "<showIf>", "eval"), {"__builtins__": {}}, {}))
    except Exception:
        return True


# ---------------------------------------------------------------------------
# VIA definition + KLE layout
# ---------------------------------------------------------------------------
class Definition:
    def __init__(self, data):
        self.raw = data
        self.name = data.get("name", "Keyboard")
        self.vendor_id = _hexint(data.get("vendorId"))
        self.product_id = _hexint(data.get("productId"))
        vpid = data.get("vendorProductId")
        if vpid and not self.vendor_id:
            self.vendor_id, self.product_id = vpid >> 16, vpid & 0xFFFF
        m = data.get("matrix") or {}
        self.rows = int(m.get("rows", 0))
        self.cols = int(m.get("cols", 0))
        layouts = data.get("layouts") or {}
        self.layout_labels = layouts.get("labels") or []
        self.keys = parse_kle(layouts.get("keymap") or [])
        self.custom_keycodes = data.get("customKeycodes") or []
        menus = data.get("menus")
        if menus is None:  # VIA v2 definitions
            menus = []
            light = data.get("lighting")
            if isinstance(light, str) and light in ("qmk_rgblight", "qmk_backlight",
                                                    "qmk_rgb_matrix", "qmk_backlight_rgblight"):
                menus = ["qmk_rgblight", "qmk_backlight"] if light == "qmk_backlight_rgblight" else [light]
        self.controls = collect_controls(menus)
        if not self.rows or not self.cols:
            raise ValueError("Definition has no matrix rows/cols")

    @classmethod
    def load(cls, path):
        with open(path, "r", encoding="utf-8-sig") as f:
            return cls(json.load(f))

    def visible_keys(self, choices):
        """Keys for the chosen layout options, with alt options shifted into place.
        choices: {group_index: option_index}"""
        base = [k for k in self.keys if k["group"] is None]
        by_go = {}
        for k in self.keys:
            if k["group"] is not None:
                by_go.setdefault(k["group"], {}).setdefault(k["option"], []).append(k)
        for g, opts in by_go.items():
            want = choices.get(g, 0)
            chosen = opts.get(want) or opts.get(0) or next(iter(opts.values()))
            ref = opts.get(0) or chosen
            dx = min(k["x"] for k in ref) - min(k["x"] for k in chosen)
            dy = min(k["y"] for k in ref) - min(k["y"] for k in chosen)
            for k in chosen:
                k2 = dict(k)
                k2["x"] += dx
                k2["y"] += dy
                base.append(k2)
        return base

    def option_groups(self):
        groups = sorted({k["group"] for k in self.keys if k["group"] is not None})
        res = []
        for g in groups:
            lab = self.layout_labels[g] if g < len(self.layout_labels) else None
            n_opts = max(k["option"] for k in self.keys if k["group"] == g) + 1
            if isinstance(lab, list):
                res.append((g, lab[0], lab[1:] or ["Option %d" % i for i in range(n_opts)]))
            elif isinstance(lab, str):
                res.append((g, lab, ["Off", "On"]))
            else:
                res.append((g, "Layout %d" % g, ["Option %d" % i for i in range(n_opts)]))
        return res


def pretty(name):
    """'solid_reactive_multiwide' -> 'Solid reactive multiwide'"""
    t = str(name).replace("_", " ").strip()
    return t[:1].upper() + t[1:]


def preview_color(effect, x, y, t, hue, sat, val, speed, seed):
    """Approximate what a QMK RGB-matrix effect looks like at key position (x, y in
    0..1) and time t (seconds). Returns (r, g, b) 0..255. A preview, not exact."""
    import colorsys
    import math
    e = (effect or "").lower().replace(" ", "_")
    h, s, v = hue / 255.0, sat / 255.0, val
    tt = t * (0.3 + 1.7 * speed / 255.0)
    if e in ("", "none", "all_off") or v <= 0:
        return (0, 0, 0)
    if "breathing" in e and "hue" not in e:
        v *= 0.15 + 0.85 * (0.5 + 0.5 * math.sin(tt * 2))
    elif e == "hue_breathing":
        h += 0.06 * math.sin(tt * 2)
    elif e == "cycle_all":
        h += tt * 0.15
    elif "gradient_left_right" in e:
        h += x * 0.5
    elif "gradient_up_down" in e:
        h += y * 0.5
    elif "left_right" in e or "riverflow" in e or "hue_wave" in e or "pixel_flow" in e:
        h += x - tt * 0.25
    elif "up_down" in e:
        h += y - tt * 0.25
    elif "out_in" in e or "beacon" in e or "pinwheel" in e or "spiral" in e or "chevron" in e or "bloom" in e:
        dx, dy = x - 0.5, (y - 0.5) * 0.4
        ang = math.atan2(dy, dx) / (2 * math.pi)
        dist = math.hypot(dx, dy)
        h += (ang if ("pinwheel" in e or "beacon" in e) else dist + (ang if "spiral" in e else 0)) - tt * 0.25
    elif "band" in e:
        d = abs(x - (tt * 0.25 % 1.4 - 0.2))
        if e.endswith("sat"):
            s *= max(0.0, 1 - d * 3)
        else:
            v *= max(0.1, 1 - d * 3)
    elif "pendulum" in e:
        h += 0.15 * math.sin(tt) * (x - 0.5)
    elif "rain" in e or "starlight" in e or "pixel" in e:
        phase = (tt * 0.7 + seed) % 1.0
        glow = max(0.0, 1 - phase * 4)
        if "jellybean" in e or "pixel" in e:
            h = (seed * 7.3) % 1.0
        v *= 0.15 + 0.85 * glow
    elif "reactive" in e or "splash" in e:
        phase = (tt * 0.5 + seed) % 3.0
        if "solid" in e:
            v *= 0.25 + 0.75 * max(0.0, 1 - phase * 3)
        else:
            v *= 0.25 + 0.75 * max(0.0, 1 - phase * 3)
            h += max(0.0, 1 - phase * 3) * 0.3
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return (int(r * 255), int(g * 255), int(b * 255))


def _hexint(v):
    if v is None:
        return None
    if isinstance(v, int):
        return v
    return int(str(v), 16)


def parse_kle(rows):
    """Parse a KLE raw layout as used by VIA. Each key's first legend is 'row,col';
    legend index 8 may hold 'group,option' for layout options."""
    keys = []
    y = 0.0
    r = rx = ry = 0.0
    for row in rows:
        if not isinstance(row, list):
            continue  # keyboard metadata object
        x = rx
        w = h = 1.0
        for item in row:
            if isinstance(item, dict):
                if "r" in item:
                    r = item["r"]
                if "rx" in item:
                    rx = item["rx"]
                    x = rx
                    y = ry
                if "ry" in item:
                    ry = item["ry"]
                    y = ry
                x += item.get("x", 0)
                y += item.get("y", 0)
                w = item.get("w", w)
                h = item.get("h", h)
                continue
            legends = str(item).split("\n")
            m = re.match(r"\s*(\d+)\s*,\s*(\d+)", legends[0])
            group = option = None
            # VIA keeps "group,option" in a later legend (normally the 4th slot)
            for leg in legends[1:]:
                g = re.fullmatch(r"\s*(\d+)\s*,\s*(\d+)\s*", leg)
                if g:
                    group, option = int(g.group(1)), int(g.group(2))
                    break
            if m:
                keys.append({"row": int(m.group(1)), "col": int(m.group(2)),
                             "x": x, "y": y, "w": w, "h": h, "r": r,
                             "group": group, "option": option})
            x += w
            w = h = 1.0
        y += 1
    return keys
