# NgpCraft for Nintendo Switch (homebrew)

A native homebrew build of the NgpCraft emulator for a Switch running custom firmware. It does not need RetroArch. It reuses the libretro core's source ([`../libretro/libretro/libretro.cpp`](../libretro/libretro/libretro.cpp)) as is, so it gets the same emulation, save format, save states and silicon cart timing. The menus follow the desktop shell: a left rail, a library of cover cards with auto-rendered thumbnails, favourites, play counts and play time.

No game ROMs or proprietary BIOS images are included.

## Install

1. Copy `ngpcraft.nro` to `sdmc:/switch/ngpcraft/ngpcraft.nro` on the SD card.
2. Copy your own `.ngp` / `.ngc` / `.npc` files to `sdmc:/switch/ngpcraft/roms/`.
3. Start it from the homebrew menu. Launch the homebrew menu from a game (title takeover), not from the album applet, so the emulator gets full memory.

On first launch the program creates these folders:

| Folder | Contents |
| --- | --- |
| `roms/` | your games |
| `saves/` | cartridge saves, `<rom name>.srm`. Same format as the libretro core. |
| `states/` | save states, `<rom name>.st1` to `.st5`, and the resume point, `<rom name>.auto` |
| `thumbnails/` | auto-rendered covers. This is a cache: you can delete it. |
| `covers/` | covers you choose, named `<rom name>.png` or `.jpg`. They replace the rendered ones. |

These files sit beside the folders:

| File | Contents |
| --- | --- |
| `bios.bin` | optional: your own BIOS dump. `ngpc_bios.bin` and `ngpc-bios.bin` work too; any other name or folder can be picked in Settings. |
| `console.bin` | the console's coin cell: BIOS settings and clock, shared by every game |
| `settings.ini`, `library.tsv` | settings; favourites, play counts and play time |
| `system/` | written by the app for the core: the BIOS in use and the link cable's peer (`ngpcraft_link.cfg`) |
| `ngpcraft.log` | the diagnostics log |
| `ngpcraft.previous.log` | the log of the run before. After a crash, this is the one to read. |

## Official BIOS

Put your own BIOS dump in `sdmc:/switch/ngpcraft/bios.bin`, or keep it anywhere on the SD card under any name: **Settings > BIOS file** opens a file browser. Files of exactly 64 KiB are marked as possible BIOS images. The file is recognised by its content, not its name. X on that setting forgets the choice and goes back to `bios.bin`.

Settings shows what it found: a colour NGPC BIOS, a monochrome NGP BIOS, or an image it does not recognise.

- **Power-on: through the BIOS** boots the way the console does: SNK logo, and on the very first boot the BIOS's own language and date setup.
- **Power-on: quick** starts the game at once. With a BIOS dump present, the dump is still the one handing over.
- **Emulated console: Auto** follows the BIOS. A monochrome dump runs the original NGP. **Colour** and **Monochrome** force one.

Without a dump, the built-in clean-room HLE BIOS is used, in quick mode only.

On hardware, one coin cell keeps the BIOS settings and the clock alive, whatever cartridge is in the slot. The Switch build does the same, like the desktop's `system.ram` and `system.rtc`:

- The setup is asked once per console, not once per game.
- The clock keeps running while the Switch is off. It is caught up on the next launch, for up to ten years.
- With no cell yet, the clock starts from the Switch's own time.
- What is kept from each session is the BIOS's settings page (0x6C00–0x6FFF).

## Link cable

Settings > Link cable: **Host** on one console, **Join** on the other, with the host's address entered in **Host address**. The address and port 7788 are shown under the setting. The two consoles must be on the same network or the same VPN.

The link uses the same wire format as the desktop emulator and the libretro core, so a Switch can play against a PC. A message appears when the cable connects or drops.

## Controls

| Where | Buttons |
| --- | --- |
| Library | Up, Down, Left and Right to move; ZL and ZR to jump two rows; A to play; Y to toggle favourite; X to change the sort; L and R to change page; + to quit |
| In game | D-pad or left stick: NGPC D-pad. B or Y: NGPC **A**. A or X: NGPC **B**. +: Option. ZL (hold): rewind. ZR (hold): fast-forward. −: menu. |
| Game menu | Save or load a state (5 slots), display mode, restart, back to the library |

Every in-game button can be changed in **Settings > Buttons**: the D-pad, NGPC A, B and Option, rewind, fast-forward, save state and load state. Any button except − can be used, including L, R, ZL, ZR, the stick clicks and the Joy-Con SL and SR buttons. One button does one thing.

- A on one action asks for its new button. If another action had that button, it loses it.
- **Set every button** asks for each action in turn. A button already given in that run is refused. − skips an action and keeps its old button if it is still free. Holding − cancels the whole run.
- Save state and load state have no button by default. They use the slot chosen in the game menu.
- Loading a state always asks first, from its button and from the menu, and shows when that state was saved.

Rewind keeps the last 20 seconds and plays them back at twice real speed. Fast-forward runs 2, 3, 4, 6 or 8 times faster, while its button is held or toggled by a press. Both are off while the link cable is connected, because the other console cannot follow.

Display modes: **full height** (758 × 720) or **sharp pixels ×4** (640 × 608, whole pixels).

## Resuming a game

Going back to the library, or quitting the app, keeps the point you left the game at. Opening the game again resumes there. **Restart the game** in the game menu starts it from the beginning.

The resume point is ignored after a change of BIOS, power-on mode, console type or language, and while the link cable is set to Host or Join.

## Screen filters

The same choices as the desktop emulator, with the same numbers (`ngpc_video.py`):

- **Screen filter**: none, scanlines, LCD grid or CRT. It can also be changed from the game menu.
- **Colour**: raw, LCD (softer, like the handheld's screen) or vivid (punchier, for a TV).
- **Smooth scaling**: linear scaling instead of square pixels.

The filter is a 4 × 4 pattern per game pixel laid over the picture. It is exact in sharp pixels mode. In full-height mode it is scaled linearly, so the lines stay even.

## Languages

The interface follows the Switch's system language: French, English, Japanese, Portuguese, Simplified Chinese or Traditional Chinese, the languages the desktop version ships. Brazilian Portuguese uses the Portuguese text. Any other system language gets English. **Settings > Interface language** overrides the choice.

French and English are written in `src/main.cpp`. The other languages are `lang/<code>.json` files, embedded at build time. Each one maps the English text to its translation. A missing entry falls back to English. An entry that changes a `%` code (`%d`, `%s`…) is ignored and logged, so a bad translation cannot crash the app. Chinese text is drawn with the Switch's Chinese system fonts; Latin and Japanese characters come from its standard font.

## Build

Install devkitPro with the `switch-dev`, `switch-sdl2`, `switch-sdl2_ttf` and `switch-sdl2_image` packages. Then run, from the repository root and in the devkitPro shell:

```sh
cmake -S switch -B switch/build -DCMAKE_TOOLCHAIN_FILE=/opt/devkitpro/cmake/Switch.cmake
make -C switch/build
```

The build writes `switch/build/ngpcraft.nro`.

## Diagnostics

`ngpcraft.log` records the emulation cost every 10 seconds as `emulation: X ms/frame`. A value under 16.6 ms holds 60 fps. The log also records how long each thumbnail took to render, and which bytes changed each time a save file is written.

It also records the memory in use, at start-up and around each game. An error while a game runs saves the game, closes it and goes back to the library with a message. The reason is in the log. If memory runs out, rewind is switched off for that game.

While a game runs, the save file is checked every 2 seconds. It is rewritten only when the cartridge's flash has changed. The console RAM and clock are written when the menu opens, on the HOME button and when the game is closed.

## Not yet

- Native 1080p output when docked: the 720p picture is scaled to the screen.
- A per-game choice of BIOS or console: these settings apply to every game.
