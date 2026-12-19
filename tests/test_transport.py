import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
mode = {"m": "echo"}
class Dev:
    def __init__(s): s.q = [b"\x99"*32]  # stale report before connect
    def open_path(s, p): pass
    def set_nonblocking(s, v): s.nb = v
    def write(s, b):
        d = bytearray(b[1:]); r = bytearray(d)
        if d[0] == 1: r[1:3] = b"\x00\x0c"
        if d[0] == 0x11: r[1] = 4
        if d[0] == 0x12 and mode["m"] == "nobuf": r[0] = 0xFF
        if d[0] == 0x04: r[4:6] = b"\x00\x04"
        m = mode["m"]
        if m == "noecho": r[0] = 0
        if m == "rid": r = b"\x00" + r
        s.q.append(bytes(r)); return len(b)
    def read(s, n, t=None): return list(s.q.pop(0)) if s.q else []
    def close(s): pass
sys.modules["hid"] = types.SimpleNamespace(device=Dev)
import zen65_core as core
for m in ["echo", "rid", "nobuf"]:
    mode["m"] = m
    log = []; kb = core.ViaKeyboard(core.HidTransport("x", log))
    assert kb.get_protocol_version() == 12 and kb.get_layer_count() == 4, m
    try: km = kb.read_keymap(4, 6, 16)
    except core.ViaError: km = kb.read_keymap_slow(4, 6, 16)
    assert km[3][5][15] == (4 if m == "nobuf" else 0), (m, km[3][5][15])
    print(m, "ok", len(log), "log lines")
mode["m"] = "noecho"; log = []
kb = core.ViaKeyboard(core.HidTransport("x", log))
try:
    kb.t.transfer(bytes([0x11])); raise SystemExit("should not accept non-echo replies")
except core.ViaError as e: print("noecho rejected OK:", e)
