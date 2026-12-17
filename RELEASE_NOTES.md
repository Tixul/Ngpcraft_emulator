# NgpCraft Emulator - what's new since v4.0.1

A short update: more fixes checked on a real Neo Geo Pocket Color, mostly sound and link
cable, and a fix for the Homebrew page.

## Fixes

- **Homebrew page: the links opened an empty page.** Each game now opens its real page on
  ngpc-dev.com.
- **Link cable games ran slightly slow.** Every byte sent over the cable took one bit too
  long. A cable exchange now takes the same time as on the console (within 0.4 %).
- **Music starts in step with the console.** In most SNK games, the sound processor got its
  first tick half a beat off. The edge that drives it was measured on the console, and the
  emulator now uses the same one.
- **Sound volume follows the real chip.** Each volume step is now 2 dB, as on the hardware,
  so quiet notes and fades sound as they should. A pitch change now takes effect at the
  right moment.
- **Timers and the serial port behave like the console's**: the four timers share one
  clock, and the serial port stops when that clock is stopped.
- **Palette changes during the picture** are no longer slowed down.

## Built-in BIOS (used when you have no BIOS file)

- **Link cable and alarm functions now give the same results as the original BIOS.** This
  includes the cable status and buffer calls and setting an alarm.
- **A game could not write to its own save area** after asking the BIOS to protect the
  flash. It now behaves like the original BIOS.
- **The screen and LED settings a game starts with** now match the console.

## Good to know

- **Online play**: both players need this version. Older versions refuse the connection and
  say so.
- **Save states** made with v4.0.1 still load. The sound volume is converted, and the
  timers may resume a fraction of a beat apart.
- **Android and RetroArch** get the same emulation fixes. The Homebrew page is desktop
  only.
