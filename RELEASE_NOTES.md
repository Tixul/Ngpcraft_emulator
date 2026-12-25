# NgpCraft Emulator - what's new since v4.0.3

This version draws and times games closer to a real Neo Geo Pocket Color, from new
measurements made on the console. Rewinding now shows the game going backwards, and the
Nintendo Switch version picks up your game where you left it.

## Closer to the console

- **Sprites disappear when the console would drop them** ("Character Over"). A program that
  reads or writes video RAM too often while the picture is being drawn loses the last sprites
  of its list on the next lines. The status bit at 0x8010 rises too. Homebrew that looked fine
  here and flickered on the console now shows it. Commercial games are practically unaffected.
- **A colour changed in the middle of a line now splits that line**: the old colour stays on
  the left, the new one shows on the right. Gradients made line by line get the same small
  step near the edge of the screen as on the hardware.
- **Video RAM accesses take the time they take on the console**, including reads of the sprite
  table and 32-bit accesses.
- **Code running from RAM is timed much closer to the console**: jumps, reads, writes, the
  stack, shifts and block copies.
- **Micro-DMA transfers take their real time, when they happen.** Their cost used to pile up
  and fall in one lump at the start of the vertical blank.

## Desktop

- **Rewind shows the real pictures.** While you hold rewind, you see the game run backwards
  instead of a still image.
- **New setting: Rewind picture** (Settings, General): every frame, one frame in four, or a
  still image. The last two are lighter for older PCs.

## Nintendo Switch

- **Your game resumes where you left it.** Going back to the library, then opening the game
  again, no longer starts it from the beginning. To start over, use Restart the game in the
  game menu.
- **Protection against crashes.** If an error happens, the game is saved and closed, and you go
  back to the library with a message. If memory runs out, only the rewind is turned off.
- **The log of the previous run is kept** as `ngpcraft.previous.log`, to help find the cause of
  a crash.

## Nintendo Switch and RetroArch

- **No more false "main battery" warning** the first time a game starts through an official BIOS.
- **The colours chosen in the BIOS for monochrome games** are now used when a game starts
  directly, without the BIOS screens.

## Good to know

- **Online play**: both players need this version. A different version is refused, with a
  message that says so.
- **Save states** made with v4.0.3 still load.
- **Android (1.6) and RetroArch** get the same emulation fixes. On Android, both devices need the
  same version to play together.
