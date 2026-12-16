# Address Space v0

Purpose:
- define the current minimal address-space object used by the bootstrap tooling
- support ROM loading, reset bootstrap views and address probing

Current source references:
- `ngpcspec.txt`
- `NGPC_SDK_MASTER_ENTRY.md`
- `StarGunner_save_lib_test/README.md`
- `StarGunner_save_lib_test/src/core/ngpc_flash.c`

Current mapped regions:
- `0x000000..0x0000FF` : internal CPU I/O page — **does not power on at `0x00`**;
  the TMP95C061 on-chip registers have documented reset values
  (see `specs/MEMORY_READ.md` § 2.2). Notably `0x60`/`0x61` = the A/D result =
  the **battery** (`specs/ADC.md`), `0x20`/`0x22`-`0x28` = the timers
  (`specs/TIMERS.md`), `0x6E` = the cartridge flash `/WE` (`specs/FLASH.md`),
  `0x70`-`0x7A` = the interrupt priority (INTxx) registers.
- `0x004000..0x006BFF` : user RAM
- `0x006C00..0x006FB7` : system-reserved RAM
- `0x006FB8..0x006FFF` : **user interrupt vector table** (18 slots of 4 bytes; the last one is `0x6FFC..0x6FFF`, INT-301) — `0x6FB8 + index * 4`,
  per the SNK SDK. `0x006FCC` (the VBlank hook) is simply slot 5. The BIOS handler
  runs first and *chains* to the pointer stored here. See `specs/FRAME_TIMING.md`.
- `0x007000..0x007FFF` : shared Z80 RAM
- `0x008000..0x008FFF` : K2GE/video registers and palette RAM
- `0x009000..0x0097FF` : SCR1 map
- `0x009800..0x009FFF` : SCR2 map
- `0x00A000..0x00BFFF` : character RAM
- `0x200000..(0x200000 + rom_size - 1)` : loaded cart ROM image
- remaining `0x200000..0x3FFFFF` addresses beyond the file size are tagged as unloaded cart flash
- `0x800000..0x9FFFFF` : the SECOND 2 MB chip of a 4 MB cartridge (MEM-103; real hardware,
  `tests/test_second_rom_chip.py`; SNK's own 1998 doc ignores two-chip carts)
- `0xFF0000..0xFFFFFF` : BIOS ROM

Current scope:
- region lookup
- region kind tagging
- ROM file offset translation for loaded cart ROM
- 2 MB cart-flash window visibility for save-related addresses such as `0x3FA000..0x3FBFFF`
- unmapped-address reporting

Cold-start values modeled (per `MEMORY_READ.md` §2):
- on-chip RAM/VRAM (Work RAM, system page, shared Z80 RAM, K2GE,
  SCR1/SCR2 maps, character RAM) read as `0x00` at reset
- `0x006F91` (OS_Version) = `0x10` on a colour console, `0x00` with the mono setting,
  whatever the cartridge header says (SYSRAM-008; the frozen Python core still seeds it
  from header byte 0x23)
- CPU I/O page (`0x000000..0x0000FF`): see the region list above and `RESET_STATE.md` § 1-bis
  (a cold boot uses the Toshiba after-reset bits, the hand-off the page the BIOS leaves)

Not modeled yet:
- mirroring
- dynamic banking behavior if required later

(Bus timing, read/write side effects, the BIOS image and the I/O page reset values are
all modelled in the C++ core now -- this list predates them.)

CLI user:
- `python ngpc_emu.py addr-info <rom> <address>`
