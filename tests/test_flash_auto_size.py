"""CART FLASH SIZE = AUTO: a file that is exactly one standard chip IS that chip.

User report (2026-12-28): a 512 KB homebrew that reads the card type the BIOS reports
(0x6C58) to pick its save block was told "16 Mbit", saved at 0x1FA000, and its .ngc grew to
2 MB. A real 4 Mbit cartridge answers 1 and the save stays inside the file.

The other half is what makes that safe: a cart whose chip is bigger than its file must still
get the bigger chip, at the moment it erases or writes past the end -- and find its save
again at the next power-on. Every case saves DIFFERENT bytes each time: a NOR cell only goes
down, so a first save on a virgin chip, or the same bytes twice, passes without any erase.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import ngpc_settings as cfg
from core import native

REPO = Path(__file__).resolve().parents[1]
HLE_IMAGE = REPO / "hle_bios" / "bios_hle.bin"
CART = 0x200000
CARD_TYPE = 0x6C58
CODE, SRC = 0x004000, 0x004100
VECT_FLASHWRITE, VECT_FLASHERS = 6, 8
KB = 1024

# card type -> (save block, its offset): what a homebrew that asks the BIOS looks up
SAVE_BLOCK = {1: (9, 0x07A000), 2: (17, 0x0FA000), 3: (33, 0x1FA000)}

needs_core = pytest.mark.skipif(not (native.available() and HLE_IMAGE.exists()),
                                reason="native core or HLE BIOS not built")


class _Settings:
    def __init__(self, mode=cfg.FLASH_AUTO):
        self.mode = mode

    def value(self, key, default=None, type=None):  # noqa: A002 -- QSettings' own name
        return self.mode if key == "general/flash_size" else default


def _rom(size: int) -> bytes:
    rom = bytearray((i * 13 + 7) & 0x7F for i in range(0x1000)) * (size // 0x1000 + 1)
    rom = rom[:size]
    for off in (0x07A000, 0x0FA000, 0x1FA000):         # the save slots are blank
        if off < size:
            rom[off:off + 0x2000] = b"\xFF" * 0x2000
    rom[0:28] = b" LICENSED BY SNK CORPORATION"
    rom[0x1C:0x20] = (0x200040).to_bytes(4, "little")
    rom[0x23] = 0x10
    rom[0x40] = 0x05
    return bytes(rom)


def _payload(seed: int) -> bytes:
    return bytes((i * seed + 1) & 0xFF for i in range(256))


def _swi(m, wa, bc=0, de=0, hl=0):
    m.write(CODE, bytes([0xF9, 0x05]))                  # swi 1 ; halt
    st = m.cpu(); st.pc = CODE; m.set_cpu(st)
    st = m.cpu()
    b3 = st.regs if st.rfp == 3 else st.banks[3]
    b3[0], b3[1], b3[2], b3[3] = wa, bc, de, hl
    m.set_cpu(st)
    m.run(4_000_000, record=False)


def _bios_save(m, block, offset, data):
    m.write(SRC, data)
    _swi(m, VECT_FLASHERS << 8, bc=block << 8)
    _swi(m, VECT_FLASHWRITE << 8, bc=1, hl=SRC, de=offset)


def _open(path, *, to_rom=True):
    from core.native_session import NativeSession
    size = path.stat().st_size
    return NativeSession(path, bios_path=HLE_IMAGE, autosave=False,
                         flash_size=cfg.flash_capacity_bytes(_Settings(), size),
                         save_to_rom=to_rom, sidecar=not to_rom,
                         save_path=path.with_suffix(".flash"))


@pytest.mark.parametrize("size, chip", [
    (512 * KB, 512 * KB), (1024 * KB, 1024 * KB), (2048 * KB, 2048 * KB),
    (300 * KB, 2048 * KB), (768 * KB, 2048 * KB), (1536 * KB, 2048 * KB),
    (4096 * KB, 4096 * KB),
])
def test_auto_presents_the_chip_the_file_names(size, chip):
    assert cfg.flash_capacity_bytes(_Settings(), size) == chip


def test_an_explicit_size_still_wins():
    assert cfg.flash_capacity_bytes(_Settings(cfg.FLASH_16M), 512 * KB) == 2048 * KB


@needs_core
@pytest.mark.parametrize("to_rom", [True, False], ids=["into-the-rom", "separate-file"])
@pytest.mark.parametrize("size, code", [(512 * KB, 1), (1024 * KB, 2), (2048 * KB, 3)])
def test_a_game_that_asks_the_bios_saves_inside_its_own_file(tmp_path, size, code, to_rom):
    """The report itself, over three power cycles."""
    path = tmp_path / "homebrew.ngc"
    path.write_bytes(_rom(size))
    previous = None
    for seed in (7, 29, 53):
        s = _open(path, to_rom=to_rom)
        try:
            seen = s.machine.read(CARD_TYPE, 1)[0]
            assert seen == code
            block, offset = SAVE_BLOCK[seen]
            if previous is not None:
                assert s.machine.read(CART + offset, 256) == previous
            previous = _payload(seed)
            _bios_save(s.machine, block, offset, previous)
            assert s.machine.read(CART + offset, 256) == previous
            assert s.commit_save()
        finally:
            s.close()
        assert path.stat().st_size == size


@needs_core
@pytest.mark.parametrize("to_rom", [True, False], ids=["into-the-rom", "separate-file"])
@pytest.mark.parametrize("code", [2, 3])
def test_a_hardcoded_save_on_a_bigger_chip_still_works(tmp_path, code, to_rom):
    """Delta Warp (8 Mbit) and StarGunner (16 Mbit) from a 512 KB file. From the second
    session on, the BIOS must report the bigger card AT POWER-ON, in both save modes."""
    path = tmp_path / "bigger.ngc"
    path.write_bytes(_rom(512 * KB))
    block, offset = SAVE_BLOCK[code]
    previous = None
    for seed in (7, 29, 53):
        s = _open(path, to_rom=to_rom)
        try:
            if previous is not None:
                assert s.machine.read(CARD_TYPE, 1)[0] == code
                assert s.machine.read(CART + offset, 256) == previous
            previous = _payload(seed)
            _bios_save(s.machine, block, offset, previous)
            assert s.machine.read(CARD_TYPE, 1)[0] == code
            assert s.machine.read(CART + offset, 256) == previous
            assert s.commit_save()
        finally:
            s.close()
    assert path.stat().st_size == (SAVE_BLOCK_CHIP[code] if to_rom else 512 * KB)


SAVE_BLOCK_CHIP = {2: 1024 * KB, 3: 2048 * KB}


@needs_core
@pytest.mark.parametrize("offset, code", [(0x0C0000, 2), (0x100000, 3), (0x180000, 3)])
def test_a_direct_write_past_the_end_reaches_a_bigger_chip(offset, code):
    """A homebrew that drives the chip itself, outside any card's top 64 KB."""
    with native.NativeMachine(_rom(512 * KB), bios=HLE_IMAGE.read_bytes()) as m:
        m.reset(bios_handoff=True)
        assert m.read(CARD_TYPE, 1)[0] == 1
        for addr, value in ((0x5555, 0xAA), (0x2AAA, 0x55), (0x5555, 0xA0), (offset, 0x42)):
            m.bus_write(CART + addr, value)
        assert m.flash_peek(CART + offset, 1) == b"\x42"
        assert m.read(CARD_TYPE, 1)[0] == code


@needs_core
@pytest.mark.parametrize("block, code", [(12, 2), (25, 3)])
def test_an_ordinary_block_past_the_end_reaches_a_bigger_chip(block, code):
    with native.NativeMachine(_rom(512 * KB), bios=HLE_IMAGE.read_bytes()) as m:
        m.reset(bios_handoff=True)
        m.flash_restore(CART + block * 0x10000, b"\x00" * 16)
        _swi(m, VECT_FLASHERS << 8, bc=block << 8)
        assert m.flash_peek(CART + block * 0x10000, 16) == b"\xFF" * 16
        assert m.read(CARD_TYPE, 1)[0] == code


@needs_core
def test_an_old_save_state_does_not_move_the_erase():
    """A state taken when Auto said 16 Mbit brings card type 3 back with its RAM. The erase
    of block 9 must still land on this 4 Mbit card's save block, not at 0x090000."""
    with native.NativeMachine(_rom(512 * KB), bios=HLE_IMAGE.read_bytes()) as m:
        m.reset(bios_handoff=True)
        _bios_save(m, 9, 0x07A000, _payload(7))
        m.write(CARD_TYPE, b"\x03")
        _bios_save(m, 9, 0x07A000, _payload(29))
        assert m.read(CART + 0x07A000, 256) == _payload(29)
        assert m.read(CARD_TYPE, 1)[0] == 1
        assert m.flash_capacity(0) == 512 * KB
