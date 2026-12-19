import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import importlib
class Dev:
    want = 1  # keyboard only understands commands shifted by this many bytes
    def __init__(s): s.q = []
    def open_path(s, p): pass
    def set_nonblocking(s, v): pass
    def write(s, b):
        w = bytearray(b[1:]) + bytearray(64)
        cmd = w[Dev.want:Dev.want+32]
        ok = all(x == 0 for x in w[:Dev.want])
        if ok and cmd[0] == 1:
            r = bytearray(Dev.want) + bytearray(cmd); r[Dev.want+2] = 12
        elif ok and cmd[0] == 0x11:
            r = bytearray(Dev.want) + bytearray(cmd); r[Dev.want+1] = 4
        else:
            r = bytearray(w[:32]); r[7] = 0x0F   # the refusal seen on the Zen65
        s.q.append(bytes(r[:64])); return 65
    def read(s, n, t=None): return list(s.q.pop(0)) if s.q else []
    def close(s): pass
sys.modules["hid"] = types.SimpleNamespace(device=Dev)
import time; time.sleep = lambda x: None
import zen65_core as core
for want in (0, 1, 2, 5):
    Dev.want = want; log = []
    kb = core.ViaKeyboard(core.HidTransport("x", log))
    try:
        v = kb.get_protocol_version(); n = kb.get_layer_count()
        print("keyboard wants shift", want, "-> protocol", v, "layers", n, "shift used", kb.t.shift)
    except core.ViaRefused as e:
        print("keyboard wants shift", want, "-> refused after trying all framings")
