# NgpCraft Emulator - what's new since v4.0.4

**Critical update: please install it if you use any version from v4.0.1 to v4.0.4.** In those
versions, Crush Roller can go black in the middle of a game, and loading a save state made with
v3.9.1 or older can crash the game or switch the console off. Both are fixed here.

This version also lets you set up your controller the way you want.

## Closer to the console

- **Crush Roller no longer loses its sound, freezes or goes black** (issue 37). The game loads
  its music while the sound processor is running, and the emulator let that processor run too
  fast during the copy. It now pauses for as long as it does on a real console.
- **Densetsu no Ogre Battle Gaiden keeps its music.** Depending on when you pressed a button,
  the music could stop for good. Same cause, same fix.
- **Copying data from the cartridge one byte at a time takes its real time.** It was slightly
  too slow.

## Desktop: controllers

- **Every controller button can be remapped** (Settings, Controls). Click a field, then press the
  button, trigger or stick direction you want. "Restore controller defaults" brings back the
  original layout.
- **Rewind, fast-forward, save state and load state can be put on the controller.** They are
  unassigned until you choose a button.
- **Each player has their own controller and their own layout.** Xbox, PlayStation, Nintendo and
  generic controllers are read on Windows, macOS and Linux. An unknown model works too: its
  buttons are shown by number.
- Controller support is still in beta. If yours does not behave as expected, please open an issue
  with its model.

## Save states

- **States made with v3.9.1 or older work again.** Since v4.0.1, loading one could switch the
  console off or crash the game. They now resume where you left them. If you kept old states
  that had stopped working, try them again.
- A state must be loaded with the BIOS it was made with (official or built-in).

## Desktop: cartridge saves

- **The "auto" flash size now follows the size of the game file**: a 512 KB, 1 MB or 2 MB game
  gets a chip of that size, as in a real cartridge. It used to be 2 MB for everyone. A game that
  writes past that size still works: the chip grows by itself. Your existing saves are kept, and
  you no longer need to choose a size by hand.

## Good to know

- **Online play**: both players need this version. A different version is refused, with a
  message that says so.
- **Save states** made with v4.0.4 still load.
- **Android (1.7), Nintendo Switch and RetroArch** get the same fixes.
