import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
mode = {}
class Dev:
    def __init__(s): s.q = []
    def open_path(s, p): pass
    def set_nonblocking(s, v): pass
    def write(s, b):
        d = bytearray(b[1:]); ack = bytearray(d); ack[7] = 0x0F
        r = bytearray(d) + bytearray(32)
        if d[0] == 1: r[1:3] = b"\x00\x0c"
        if d[0] == 0x11: r[1] = 4
        if d[0] == 0x12: r[4:6] = b"\x00\x0f"   # sparse chunk: only one key (KC_L) - must NOT look refused
        if mode["m"] == "refuse": s.q.append(bytes(ack) + bytes(32))
        elif mode["m"] == "ack": s.q += [bytes(ack) + bytes(32), bytes(r[:64])]
        else: s.q.append(bytes(r[:64]))
        return 65
    def read(s, n, t=None): return list(s.q.pop(0)) if s.q else []
    def close(s): pass
sys.modules["hid"] = types.SimpleNamespace(device=Dev)
import zen65_core as core
# the exact refusal seen in the user's log
for m in ["refuse", "ack", "normal"]:
    mode["m"] = m; log = []
    kb = core.ViaKeyboard(core.HidTransport("x", log))
    try:
        v = kb.get_protocol_version(); lc = kb.get_layer_count(); km = kb.read_keymap(4, 6, 16)
        print(m, "-> protocol", v, "layers", lc, "key(0,0)=", hex(km[0][0][0]), "ack_mode", kb.t.ack_mode)
        assert v == 12 and lc == 4 and km[0][0][0] == 0x0F
    except core.ViaRefused as e:
        print(m, "-> refused:", e); assert m == "refuse"
