# NgpCraft Emulator - what's new since v3.16.1

This update adds an online catalogue of homebrew games and patches, and brings a large
accuracy pass. Small test programs were run on a real Neo Geo Pocket Color, and the
emulator was corrected wherever it did not match what the console showed.

## Homebrew and patches

- **Two new pages in the sidebar: Homebrew and Patches.** They show the lists published on
  ngpc-dev.com. Homebrew lists the games whose authors allowed it, with screenshots and a link
  to the game's page. Patches lists translations, fixes and leaderboard patches, and finds the
  matching game in your library, even a cartridge that has already been played and saved on.
- **Install a patch without touching your file.** The patch is applied each time the game
  starts. Right-click the game in the library to switch patches or go back to the original.
  *Make a patched copy* writes a new ROM next to yours instead.
- **A patched game has its own save.** Playing the original again never loads the patched
  game's save. The first time, if the original already has a save, you choose whether the
  patched game starts a new game or from a copy of it. The original save is only read.
- **Nothing goes online unless you allow it.** The first start asks whether the emulator may
  check for updates and show the catalogue. *Settings > Internet* changes this at any time.

## Closer to the real console

- **Raster effects land on the right line.** The line counter games read during the frame now
  runs one line ahead of the screen, as on the console. A status bar split one line off, which
  a user reported, is now correct.
- **More exact timing.** The memory bus is now emulated access by access. 30 timing
  measurements taken on the console now match to the cycle. Writes to video memory during
  the picture were too slow, and are now at the measured speed.
- **Long memory copies can be interrupted halfway**, as on the console. A raster effect that
  fires during a big copy now happens on time.
- **Processor fixes**, each one checked against the console: division results when the answer
  does not fit, the way interrupts save and restore state, instructions that do not exist,
  and several rarely used instructions found missing by a sweep of the game library.
- **Hardware registers behave like the console's**: 16-bit timer mode, the watchdog, the
  battery level reading, the interrupt status registers, and what every I/O register reads
  back.
- **Per-line background colour changes** take effect on the line the game intended.

## Built-in BIOS (used when you have no BIOS file)

- **The system font now has the Japanese characters** (hiragana, katakana and the clock
  kanji), plus the gauge, frame and arrow symbols. Games that print Japanese text with the
  BIOS font now show it. Every character was drawn from scratch.
- **Booting with a real BIOS file showed a white screen for a few seconds** instead of the BIOS
  intro on a console that was already set up. Fixed.
- **The colour scheme chosen in the BIOS settings** is now applied when a game starts directly.
- **Link cable with the built-in BIOS: Last Blade, Match of the Millennium, King of Fighters
  and Card Fighters' Clash could not find the other console** since v3.15. These games bring
  their own cable code, which expects the BIOS to keep its data exactly where the real one
  does. The built-in BIOS now does. Party Mail and the other link games still work.

## Video recording

- **Recording a video no longer saves only the sound when ffmpeg is missing** (issue #35).
  Without ffmpeg the emulator now writes an AVI file with picture and sound, which every
  common player and video site reads. With ffmpeg installed, or `ffmpeg.exe` placed next to
  the emulator, you still get a smaller MP4.

## Online play

The timing changes mean that both players need this version to play together online. Older
versions refuse the connection and say so.

## Android and RetroArch

The Android app and the RetroArch core carry the same emulation core and get all the accuracy
fixes above. The catalogue and the Internet settings are desktop only.

## For developers

- The C++ core is now the only reference. The Python execution core is frozen: it is kept for
  the inspection tools, and its tests no longer run by default (`pytest --python-gele` runs them).
- New tests pin every console measurement used above, so a later change cannot undo one of
  them without a test turning red.
