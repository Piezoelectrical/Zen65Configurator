# Zen65 Configurator

A small Windows desktop app for remapping keys and changing RGB lighting on the
**WOBKEY Zen65** — a lightweight alternative to VIA that doesn't need a browser.

It talks the same VIA raw-HID protocol as [usevia.app](https://usevia.app), so it
should also work with other VIA-compatible keyboards when given their VIA JSON.

> Not affiliated with or endorsed by WOBKEY or the VIA project.

## Features

- **Keymap editor** — see what every key does on every layer, click a key and pick
  a new action. Changes are written to the keyboard straight away and keep working
  in wireless mode.
  - Basic, navigation, media, numpad, layer, lighting and keyboard-specific keys
    (2.4G, BLE1–3, battery, logo lighting …) from the JSON
  - Free-form entry for anything else: `LCTL(KC_C)`, `MO(1)`, `LT(1,KC_SPC)`,
    `MT(LSFT,KC_ENT)`, raw hex like `0x7C00`
  - The Fn layer is labelled automatically
  - Layout options from the JSON (e.g. Split CapsLock)
  - Back up / restore the whole keymap to a file
- **Lighting** — effect, brightness, speed and colour, built from the JSON's
  lighting menus, with an animated preview of the current effect.
- **Diagnostics** — Help → Diagnostics shows every message exchanged with the
  keyboard, for troubleshooting.

## Download

Prebuilt EXEs are attached to each [release](../../releases), built by GitHub
Actions from this source. You can also build it yourself (below).

## Usage

1. Plug the Zen65 in with a USB cable and switch it to **wired mode** (Fn + T).
2. Close usevia.app / the VIA app if it's open.
3. Open `Zen65Configurator.exe`, choose **File → Load VIA JSON…** and pick the
   JSON for your keyboard from WOBKEY's wiki (Zen65 → Driver & Firmware). The
   app remembers it.
4. The app connects automatically (or press **Connect**).

**Example — make Fn + Shift send Print Screen:** pick the *Fn* layer, click the
Shift key, then click **PrtSc** on the *Basic* tab.

## Build the EXE yourself

Requires Python 3.9+ from [python.org](https://www.python.org/downloads/) (with
"Add python.exe to PATH" and Tcl/Tk ticked in the installer).

```bat
build.bat
```

The app ends up in `dist\Zen65Configurator.exe`. Windows SmartScreen may warn
about an unsigned EXE you built yourself: *More info → Run anyway*.

To run from source instead:

```bat
pip install -r requirements.txt
python zen65_configurator.py
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No VIA keyboard found" | Use a data-capable USB cable, wired mode, close VIA, press Refresh. |
| "The JSON is for XXXX:XXXX but this keyboard is …" | Load the JSON that matches your firmware — the product ID changes between Zen65 firmware versions (e.g. `0x3025` vs `0x30A1`). |
| Keyboard "refuses every VIA request" / keymap reads as blank | The firmware isn't answering VIA requests (in Diagnostics every reply is the request echoed back with `0f` at byte 7). Update the keyboard firmware and use the JSON that goes with it — see WOBKEY's wiki or support@wobkey.com. |
| Lighting keys do nothing | Try the `RM_*` buttons on the *Lighting keys* tab instead of `RGB_*`. |

Factory reset on the Zen65: hold **Fn + End** for 3 seconds (resets lighting and
key configurations).

## Project layout

| File | What it is |
|---|---|
| `zen65_configurator.py` | The Tkinter app |
| `zen65_core.py` | VIA protocol, keycodes, VIA JSON and KLE layout parsing (no GUI, testable) |
| `build.bat` | Builds the one-file EXE with PyInstaller |
| `tests/` | Tests against simulated keyboards — run `python tests/run_all.py` |
| `.github/workflows/build.yml` | Builds the EXE on every push; attaches it to releases for `v*` tags |

## Limitations

- Rotary encoder (knob) turn actions can't be remapped yet; the knob press can.
- Macros can be assigned to keys but not recorded/edited.
- The lighting preview is an approximation of the firmware's effects.

## License

[MIT](LICENSE)
