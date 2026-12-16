#!/usr/bin/env python3
"""Depouillement des ROM v24 -- le BUS au cycle pres (chantier BUS, 15/12/2026).

    python hw_calibration/v24_gate.py            # coeur contre console, ecart par ligne

Deux ROM, flashees et photographiees sur une NGPC le 15/12 (passes identiques) :

  a_bus_calib_v24.ngc         (hw_test_bus, md5 a5775d9d...)   14 acces de donnee,
                              colonne BEXCS = 02H (le reglage du BIOS) + la relecture
                              des registres de bus en ecriture seule
  a_conformite_calib_v24.ngc  (hw_test_conformite, md5 a90938dc...) 16 instructions :
                              MUL/MULS/DIV/DIVS, prefixe C7, CPIR, jp #24, nop

⚡ CE QUE LA CONSOLE A TRANCHE, et que le modele « bus a l'evenement » reproduit :
  - un acces se paie PAR CYCLE DE BUS (4 cy) : mot impair et 32 bits = 2 cycles,
    32 bits impair = 3 ; les registres internes (SFR) sont sur 8 bits ;
  - une donnee lue dans le BIOS coute comme la RAM (bus 16 bits sans attente) ;
  - MUL/DIV en forme registre = etats du catalogue 900/L1 (x 2 cycles) ;
  - le prefixe C7/D7/E7 coute 1 etat de plus ;
  - B0CS..BEXCS (68H-6CH), DREFCR (5AH), DMEMCR (5BH) se relisent FFH.

Chaque cout vient d'une DIFFERENCE (T16 - T8) : le cadre de la boucle s'annule.
Ce banc ne mesure PAS les colonnes 01H/00H/03H de BEXCS (le cœur ne modelise pas les
attentes programmables : aucun jeu ne touche BEXCS apres le BIOS).
"""

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BUS_ROM = ROOT / "hw_calibration" / "a_bus_calib_v24.ngc"
CONF_ROM = ROOT / "hw_calibration" / "a_conformite_calib_v24.ngc"

# hw_test_bus, colonne 02H : cout d'UN acces (cycles), (T16 - T8) / 512.
BUS_SILICON = {
    1: ("lecture octet RAM", 20), 2: ("lecture mot RAM", 20),
    3: ("mot RAM impair", 24), 4: ("32 bits RAM", 24), 5: ("32 bits RAM impair", 28),
    6: ("ecriture mot RAM", 20), 7: ("mot registre video", 20), 8: ("mot donnee BIOS", 24),
    9: ("SFR adresse courte", 20), 10: ("SFR adresse longue", 24), 11: ("nop (code en RAM)", 4),
    12: ("mot RAM (code en RAM)", 12), 13: ("32 bits (code en RAM)", 16),
    14: ("mot impair (code en RAM)", 16),
}
# Relecture 0x5500 : 3C 3D 3E 3F 5A / 5B 5C 5D 5E 5F / 68 69 6A 6B 6C
READBACK_SILICON = bytes([0x20, 0xFF, 0x80, 0x7F, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
                          0xFF, 0xFF, 0xFF, 0xFF, 0xFF])
# hw_test_conformite : cout d'UNE instruction (cycles), (T16 - T8) / 256. 0..D en RAM.
CONF_SILICON = [
    ("nop (RAM)", 4), ("mul wa,c", 22), ("muls wa,c", 18), ("mul xwa,bc", 28),
    ("muls xwa,bc", 24), ("div wa,c", 30), ("divs wa,c", 36), ("div xwa,bc", 46),
    ("divs xwa,bc", 52), ("ld a,c", 4), ("ld a,qa (C7)", 6), ("ld a,c + mul", 26),
    ("ld a,qa + mul", 28), ("cpir / iteration", 11.5), ("jp #24 (cartouche)", 20),
    ("nop (cartouche)", 4),
]
TOL = 0.6       # cycles : la console affiche une decimale, ses passes sont identiques


def _machine(rom: Path, frames: int):
    from core import native
    m = native.NativeMachine(rom.read_bytes(), bios=(ROOT / "bios.bin").read_bytes())
    m.set_timing_silicon()
    m.reset(bios_handoff=True)
    for _ in range(frames):
        m.write(0x00B0, bytes([0]))
        m.run_frames(1)
    return m


def _u16s(m, a: int, n: int):
    return struct.unpack(f"<{n}H", m.read(a, 2 * n))


def read_bus():
    m = _machine(BUS_ROM, 400)
    t8, t16 = _u16s(m, 0x5400, 64), _u16s(m, 0x5480, 64)
    costs = {t: (t16[t] - t8[t]) / 512 for t in BUS_SILICON}   # colonne k = 0 (02H)
    return costs, bytes(m.read(0x5500, 15))


def read_conf():
    m = _machine(CONF_ROM, 300)
    t8, t16 = _u16s(m, 0x5400, 16), _u16s(m, 0x5440, 16)
    return [(t16[i] - t8[i]) / 256 for i in range(16)]


def main() -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    bad = 0
    costs, rb = read_bus()
    print("=== a_bus_calib_v24 : un acces, BEXCS = 02H ===")
    for t, (lab, si) in BUS_SILICON.items():
        ok = abs(costs[t] - si) < TOL
        bad += not ok
        print(f"  {t:2d} {lab:24s} coeur {costs[t]:6.2f}  console {si:5}  {'ok' if ok else 'ECART'}")
    ok = rb == READBACK_SILICON
    bad += not ok
    print(f"  relecture  coeur {rb.hex(' ')}\n             console {READBACK_SILICON.hex(' ')}  {'ok' if ok else 'ECART'}")
    print("=== a_conformite_calib_v24 : une instruction ===")
    for (lab, si), c in zip(CONF_SILICON, read_conf()):
        ok = abs(c - si) < TOL
        bad += not ok
        print(f"  {lab:24s} coeur {c:6.2f}  console {si:5}  {'ok' if ok else 'ECART'}")
    print("VERDICT", "VERT" if not bad else f"{bad} ECART(S)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
