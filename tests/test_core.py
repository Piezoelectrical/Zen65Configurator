import os, sys, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import zen65_core as core

# --- fake VIA v12 keyboard (5x15, 4 layers)
class FakeKB:
    def __init__(s, rows=5, cols=15, layers=4, proto=12):
        s.rows, s.cols, s.layers, s.proto = rows, cols, layers, proto
        s.mem = bytearray(layers*rows*cols*2)
        for i in range(0, len(s.mem), 2): s.mem[i+1] = 0x04 + (i//2) % 26
        s.vals = {(3,1):[200],(3,2):[5],(3,3):[128],(3,4):[10,255]}
        s.saved = []
    def transfer(s, d, probe=False):
        d = bytearray(d) + bytearray(32-len(d)); r = bytearray(d)
        c = d[0]
        if c == 1: r[1], r[2] = s.proto >> 8, s.proto & 0xFF
        elif c == 0x11: r[1] = s.layers
        elif c == 0x12:
            off = d[1]<<8|d[2]; n = d[3]; r[4:4+n] = s.mem[off:off+n]
        elif c == 0x05:
            l,ro,co = d[1:4]; i = ((l*s.rows+ro)*s.cols+co)*2; s.mem[i:i+2] = d[4:6]
        elif c == 0x07: s.vals[(d[1],d[2])] = list(d[3:5])
        elif c == 0x08:
            v = s.vals.get((d[1],d[2]),[0,0]); r[3:3+len(v)] = bytes(v)
        elif c == 0x09: s.saved.append(d[1])
        elif c == 0x02: r[2:6] = (1).to_bytes(4,'big')
        else: r[0] = 0xFF
        return bytes(r)
    def close(s): pass

f = FakeKB(); kb = core.ViaKeyboard(f)
assert kb.get_protocol_version() == 12
assert kb.get_layer_count() == 4
km = kb.read_keymap(4, 5, 15)
assert km[0][0][0] == 0x04 and km[0][0][1] == 0x05, km[0][0][:3]
kb.set_keycode(1, 2, 3, 0x5221)
assert kb.read_keymap(4,5,15)[1][2][3] == 0x5221
assert kb.get_value(3, 4, 2) == [10, 255]
kb.set_value(3, 2, [7]); assert f.vals[(3,2)][0] == 7
kb.save_values(3); assert f.saved == [3]
assert kb.get_layout_options() == 1

kc = core.KeycodeSet(12, [{"name":"BT_1","shortName":"BT1"}])
for s in ["KC_A","MO(1)","LCTL(KC_C)","LT(2,KC_SPC)","MT(LSFT,KC_ENT)","RGB_TOG","RM_NEXT","QK_BOOT","TG(3)","MACRO03","BT_1","KC_TRNS","LCTL(LSFT(KC_ESC))"]:
    c = kc.parse(s); back = kc.name(c)
    assert kc.parse(back) == c, (s, hex(c), back)
    print(f"{s:22} 0x{c:04X} {back:22} [{kc.label(c)}]")
assert kc.parse("MO(1)") == 0x5221 and kc.parse("QK_BOOT") == 0x7C00 and kc.parse("a") == 4
old = core.KeycodeSet(10)
assert old.parse("MO(1)") == 0x5101 and old.name(0x5101) == "MO(1)" and old.name(0x5C00) == "QK_BOOT"
assert old.name(0x6200 | 0x28) == "MT(LSFT,KC_ENT)"

# --- definition: 65% KLE w/ a layout option on spacebar + custom menus w/ showIf
kle = [[{"x":0},"0,0","0,1",{"w":2},"0,13"],
       ["1,0",{"w":1.5},"1,1"],
       [{"w":6.25},"4,5\n\n\n0,0",{"x":-6.25,"y":1.2,"w":2.75},"4,3\n\n\n0,1",{"w":3.5},"4,6\n\n\n0,1"]]
menus = [{"label":"Lighting","content":[{"label":"Backlight","content":[
   {"label":"Effect","type":"dropdown","options":[["Off",0],["Wave",3]],"content":["id_fx",0,2]},
   {"showIf":"{id_fx} != 0","label":"Brightness","type":"range","options":[0,100],"content":["id_br",0,1]},
   {"showIf":"{id_fx} != 0 && {id_fx} == 3","label":"Color","type":"color","content":["id_col",0,4]}]}]}]
d = core.Definition({"name":"Zen65","vendorId":"0x342D","productId":"0xE4C5","matrix":{"rows":5,"cols":15},
    "layouts":{"labels":[["Spacebar","6.25u","Split"]],"keymap":kle},"menus":menus,"customKeycodes":[{"name":"BT_1"}]})
assert (d.vendor_id, d.product_id) == (0x342D, 0xE4C5)
print("keys", [(k["row"],k["col"],k["x"],k["y"],k["w"]) for k in d.keys])
assert d.keys[2]["x"] == 2 and d.keys[2]["w"] == 2
assert d.keys[4]["x"] == 1 and d.keys[4]["w"] == 1.5
alt = d.visible_keys({0:1}); spl = [k for k in alt if k["row"]==4]
assert min(k["y"] for k in spl) == 2 and min(k["x"] for k in spl) == 0, spl
print("groups", d.option_groups()); assert d.option_groups()==[(0,"Spacebar",["6.25u","Split"])]
print("controls", [(s, c["label"]) for s, c in d.controls])
assert core.eval_show_if("{id_fx} != 0", {"id_fx":0}) is False
assert core.eval_show_if("{id_fx} != 0 && {id_fx} == 3", {"id_fx":3}) is True
assert core.eval_show_if("!{a}", {"a":0}) is True
assert core.eval_show_if("__import__('os')", {}) is True  # rejected, treated as visible
b = core.Definition({"matrix":{"rows":5,"cols":15},"layouts":{"keymap":kle},"menus":["qmk_rgb_matrix"]})
assert [c["content"][1:] for _,c in b.controls] == [[3,1],[3,2],[3,3],[3,4]]
print("ALL OK")
