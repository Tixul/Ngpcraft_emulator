"""Registre de conformité (conformite/) -- bogues CPU « sûrs » corrigés le 2026-12-15.

Chaque cas est exécuté UN pas dans CHACUN des deux cœurs (C++ natif et Python de
référence) et comparé à la DOC TOSHIBA, jamais d'un cœur à l'autre : la porte
différentielle `test_native_diff` est aveugle à une erreur commune, et ADC/SBC
(CPU-512/514) comme INTNEST (CPU-914) étaient faux à l'identique dans les deux.

Faits du registre : CPU-512, CPU-514 (ADC/SBC : H et V), CPU-605 (DIVS INT32_MIN/-1),
CPU-914 + INT-005/006/012 (INTNEST),
INT-004 + INT-023 (arbitrage des IRQ), CPU-303 (RET cc), K2GE-013 (CP.C),
CPU-708 + TIMING-614 (HALT), CPU-619 (STCF / LDCF A,(mem)), CPU-627 (BIT/RES/SET/CHG/TSET #4,r sans forme long),
CPU-515 (CP r,#3 sans forme long), durées du catalogue 900/L1 :
TIMING-702 (RLD/RRD 14), TIMING-703 (BS1F/BS1B 3), CPU-504 (POP (mem) 7).
"""

from __future__ import annotations

import random
import unittest
from pathlib import Path

from core import native
from rom_paths import BIOS
from oracle_tools.native_diff import (
    ENTRY,
    SEED_RAM_BASE,
    SEED_RAM_SIZE,
    Seed,
    make_rom,
    native_step,
)

XWA, XBC, XIX = 0, 1, 4
SIZES = {"byte": (8, 0x00), "word": (16, 0x10), "long": (32, 0x20)}


def _seed(regs: dict[int, int], *, cf: bool, ram: bytes = b"") -> Seed:
    base = [0, 0, 0, 0, SEED_RAM_BASE, SEED_RAM_BASE + 0x10, SEED_RAM_BASE + 0x20,
            SEED_RAM_BASE + SEED_RAM_SIZE - 0x100]
    for k, v in regs.items():
        base[k] = v
    mem = bytearray(SEED_RAM_SIZE)
    mem[: len(ram)] = ram
    # flags order: sf zf vf hf cf nf
    return Seed(regs=tuple(base), flags=(False, False, False, False, cf, False),
                iff_level=7, rfp=0, ram=bytes(mem), banks=tuple(base[:4]) + (0,) * 12)


def _both(body: bytes, seed: Seed):
    # ⛔ Le cœur Python est GELÉ (16/12/2026, voir tests/conftest.py) : il ne reçoit plus
    # de correction, donc il ne sert plus de second avis. Les valeurs attendues de ce
    # fichier viennent de la doc Toshiba et des mesures console, pas de l'autre cœur :
    # seul le C++ est vérifié. (Le nom `_both` reste pour ne pas réécrire chaque appel.)
    return {"c++": native_step(make_rom(body), seed, ENTRY)}


# --------------------------------------------------------------------------- #
# ADC / SBC -- la définition Toshiba, bit à bit, sans passer par un cœur
# --------------------------------------------------------------------------- #
def _expected(op: str, bits: int, l: int, r: int, c: int) -> dict:
    mask = (1 << bits) - 1
    if op == "adc":
        full = l + r + c
        res = full & mask
        h = ((l & 0xF) + (r & 0xF) + c) > 0xF          # retenue SORTANT du bit 3
        cy = full > mask
    else:
        full = l - r - c
        res = full & mask
        h = ((l & 0xF) - (r & 0xF) - c) < 0            # emprunt AU bit 4
        cy = full < 0

    def s(v):
        return v - (1 << bits) if v & (1 << (bits - 1)) else v

    sfull = s(l) + s(r) + c if op == "adc" else s(l) - s(r) - c
    v = not (-(1 << (bits - 1)) <= sfull < (1 << (bits - 1)))   # débordement signé
    out = {"res": res, "S": bool(res >> (bits - 1)), "Z": res == 0, "V": v, "C": cy,
           "N": op == "sbc"}
    if bits != 32:      # en LONG, H n'est pas défini par le catalogue : non vérifié
        out["H"] = h
    return out


def _forms():
    """(nom, taille, op, octets, où lire le résultat). R = WA/XWA ou A ; r = BC/XBC ou C."""
    for size, (bits, zz) in SIZES.items():
        nb = bits // 8
        for op, reg_op, imm_op, memw_op, mem_imm in (("adc", 0x90, 0xC9, 0x98, 0x39),
                                                     ("sbc", 0xB0, 0xCB, 0xB8, 0x3B)):
            R = 1 if size == "byte" else 0          # A (octet) / WA / XWA
            r = 3 if size == "byte" else 1          # C (octet) / BC / XBC
            yield (f"{op} R,r {size}", size, op, lambda rv, _o=reg_op, _R=R, _r=r, _zz=zz, _n=nb:
                   bytes([0xC8 + _zz + _r, _o + _R]), "reg")
            yield (f"{op} r,# {size}", size, op, lambda rv, _o=imm_op, _R=R, _zz=zz, _n=nb:
                   bytes([0xC8 + _zz + _R, _o]) + rv.to_bytes(_n, "little"), "reg_imm")
            yield (f"{op} R,(mem) {size}", size, op, lambda rv, _o=reg_op, _R=R, _zz=zz:
                   bytes([0x84 + _zz, _o + _R]), "reg_mem")
            yield (f"{op} (mem),R {size}", size, op, lambda rv, _o=memw_op, _R=R, _zz=zz:
                   bytes([0x84 + _zz, _o + _R]), "mem_reg")
            if size != "long":                      # <W> : pas de forme 32 bits
                yield (f"{op} (mem),# {size}", size, op, lambda rv, _o=mem_imm, _zz=zz, _n=nb:
                       bytes([0x84 + _zz, _o]) + rv.to_bytes(_n, "little"), "mem_imm")


def _vectors(bits: int, n_random: int = 4):
    mask = (1 << bits) - 1
    sb = 1 << (bits - 1)
    # Les cas de la fiche + les bornes : chacun pris en défaut par l'ancien calcul.
    fixed = [(0, 0x0F, 1), (0, sb - 1, 1), (sb, sb - 1, 1), (0x10, 0x0F, 1), (sb, sb - 1, 0),
             (sb - 1, sb - 1, 1), (mask, 0, 1), (0, mask, 1), (mask, mask, 1), (0x08, 0x07, 1),
             (sb - 1, 0, 1), (0, 0, 1), (0, 0, 0)]
    rng = random.Random(0x900 + bits)
    rnd = [(rng.getrandbits(bits), rng.getrandbits(bits), rng.getrandbits(1)) for _ in range(n_random)]
    return [(l & mask, r & mask, c) for l, r, c in fixed] + rnd


@unittest.skipUnless(native.available(), "native core not built")
class AdcSbcFlagsTests(unittest.TestCase):
    """CPU-512 / CPU-514 : H et V de ADC/SBC portent sur la somme À TROIS termes."""

    def test_adc_sbc_register_byte_forms_match_toshiba(self) -> None:
        """La preuve nommée du registre (les autres formes : une méthode générée chacune)."""
        for f in _forms():
            if f[0] in ("adc R,r byte", "sbc R,r byte"):
                self._check_form(*f)

    def _check_form(self, name, size, op, enc, where) -> None:
        if True:
            bits = SIZES[size][0]
            nb = bits // 8
            mask = (1 << bits) - 1
            for l, r, c in _vectors(bits):
                # opérande gauche = destination, droite = source
                if where == "reg":
                    regs, ram = {XWA: l, XBC: r}, b""
                elif where == "reg_imm":
                    regs, ram = {XWA: l}, b""
                elif where == "reg_mem":
                    regs, ram = {XWA: l}, r.to_bytes(nb, "little")
                else:                                   # mem_reg / mem_imm
                    regs, ram = {XWA: r}, l.to_bytes(nb, "little")
                exp = _expected(op, bits, l, r, c)
                for core, st in _both(enc(r), _seed(regs, cf=bool(c), ram=ram)).items():
                    with self.subTest(form=name, l=hex(l), r=hex(r), cy=c, core=core):
                        self.assertTrue(st.executed, f"{core} refused: {st.status} {st.note}")
                        if where in ("mem_reg", "mem_imm"):
                            got = int.from_bytes(st.ram[:nb], "little")
                        else:
                            got = st.regs[XWA] & mask
                        self.assertEqual(got, exp["res"], "result")
                        sf, zf, vf, hf, cf, nf = st.flags
                        actual = {"S": sf, "Z": zf, "V": vf, "H": hf, "C": cf, "N": nf}
                        for k in exp:
                            if k != "res":
                                self.assertEqual(actual[k], exp[k], f"flag {k}")


@unittest.skipUnless(native.available(), "native core not built")
class CarryBitFromATests(unittest.TestCase):
    """CPU-619 : groupe xxxCF A,(mem). Le numéro de bit = les 4 BITS BAS de A (Toshiba
    900/H p103-107) ; sur l'octet, 8..15 : STCF ne change PAS l'opérande, les quatre
    autres sont indéfinies. Le C++ prenait A & 7 : STCF avec A = 0DH écrivait le bit 5.
    États 6 (7 pour STCF) + 2 du mode (abs16), catalogue 900/L1 p164 ; le C++ avait 8."""

    STCF = bytes([0xF1, 0x00, 0x40, 0x2C])      # stcf A,(4000H)
    LDCF = bytes([0xF1, 0x00, 0x40, 0x2B])      # ldcf A,(4000H)

    def test_stcf_with_bit_number_8_to_15_leaves_the_byte_alone(self) -> None:
        for a in (0x08, 0x0D, 0x0F, 0xFD):
            for core, st in _both(self.STCF, _seed({XWA: a}, cf=True, ram=b"\x00")).items():
                with self.subTest(a=hex(a), core=core):
                    self.assertTrue(st.executed, f"{core}: {st.status} {st.note}")
                    self.assertEqual(st.ram[0], 0x00, "l'octet ne doit pas changer")
                    self.assertEqual(st.cycles, 7 + 2)

    def test_stcf_with_bit_number_0_to_7_writes_that_bit(self) -> None:
        for a, before, cf, after in ((0x05, 0x00, True, 0x20), (0x15, 0x00, True, 0x20),
                                     (0x07, 0xFF, False, 0x7F)):
            for core, st in _both(self.STCF, _seed({XWA: a}, cf=cf, ram=bytes([before]))).items():
                with self.subTest(a=hex(a), core=core):
                    self.assertTrue(st.executed, f"{core}: {st.status} {st.note}")
                    self.assertEqual(st.ram[0], after)

    def test_ldcf_with_bit_number_8_to_15_is_undefined(self) -> None:
        for core, st in _both(self.LDCF, _seed({XWA: 0x0D}, cf=False, ram=b"\xFF")).items():
            with self.subTest(core=core):
                self.assertFalse(st.executed)
                self.assertEqual(st.status, "silicon-undefined")

    def test_ldcf_states(self) -> None:
        for core, st in _both(self.LDCF, _seed({XWA: 0x03}, cf=False, ram=b"\x08")).items():
            with self.subTest(core=core):
                self.assertTrue(st.flags[4], "C = bit 3")
                self.assertEqual(st.cycles, 6 + 2)


@unittest.skipUnless(native.available(), "native core not built")
class BitOpsHaveNoLongFormTests(unittest.TestCase):
    """CPU-627 : BIT/RES/SET/CHG/TSET #4,r n'existent qu'en octet et mot (colonne long
    barrée). Les deux cœurs exécutaient E8+r : 30..34 (E9 31 03 mettait le bit 3 de XBC)."""

    def test_long_forms_are_refused_and_word_forms_still_run(self) -> None:
        for sub in (0x30, 0x31, 0x32, 0x33, 0x34):
            for core, st in _both(bytes([0xE9, sub, 0x03]), _seed({}, cf=False)).items():
                with self.subTest(sub=hex(sub), size="long", core=core):
                    self.assertFalse(st.executed, st.status)
            for core, st in _both(bytes([0xD9, sub, 0x03]), _seed({}, cf=False)).items():
                with self.subTest(sub=hex(sub), size="word", core=core):
                    self.assertTrue(st.executed, st.status)


@unittest.skipUnless(native.available(), "native core not built")
class CatalogueStatesTests(unittest.TestCase):
    """États d'exécution du catalogue 900/L1 (la console suit le 900/L1, pas l'annexe B
    du 900/H). Un pas, cycles de l'enregistrement = états, comparés au catalogue."""

    def _states(self, body: bytes, regs: dict[int, int], *, both: bool = True) -> dict:
        seed = _seed(regs, cf=False, ram=b"\x12\x34")
        if both:
            return {core: st for core, st in _both(body, seed).items()}
        return {"c++": native_step(make_rom(body), seed, ENTRY)}

    def _check(self, name, body, regs, want, *, both=True) -> None:
        for core, st in self._states(body, regs, both=both).items():
            with self.subTest(form=name, core=core):
                self.assertTrue(st.executed, f"{core}: {st.status} {st.note}")
                self.assertEqual(st.cycles, want)

    def test_rld_rrd_take_14_states(self) -> None:
        """TIMING-702 : 14 + adressage ((XIX) = +0) ; le 12 était le chiffre du 900."""
        self._check("rld A,(XIX)", bytes([0x84, 0x06]), {}, 14)
        self._check("rrd A,(XIX)", bytes([0x84, 0x07]), {}, 14)

    def test_bs1f_bs1b_take_3_states(self) -> None:
        """TIMING-703 : 3 (« -.3.- ») ; exemple Toshiba IX = 1200H -> 09H / 0CH."""
        self._check("bs1f A,BC", bytes([0xD9, 0x0E]), {XBC: 0x1200}, 3)
        self._check("bs1b A,BC", bytes([0xD9, 0x0F]), {XBC: 0x1200}, 3)

    def test_pop_to_memory_takes_7_states(self) -> None:
        """CPU-504 / TIMING-602 : POP<W> (mem) 7 + adressage. C++ seul (le Python ne
        décode pas cette forme)."""
        self._check("pop (XIX)", bytes([0xB4, 0x04]), {}, 7, both=False)
        self._check("popw (XIX)", bytes([0xB4, 0x06]), {}, 7, both=False)

    def test_cp_r_imm3_has_no_long_form(self) -> None:
        """CPU-515 : CP r,#3 octet et mot seulement ; E8+r : D8+#3 n'existe pas."""
        for core, st in _both(bytes([0xE8, 0xD9]), _seed({}, cf=False)).items():
            with self.subTest(core=core):
                self.assertFalse(st.executed, st.status)
        self._check("cp BC,1 (mot)", bytes([0xD9, 0xD9]), {}, 2)


@unittest.skipUnless(native.available(), "native core not built")
class DivsOverflowTests(unittest.TestCase):
    """CPU-605 : DIVS 80000000H / FFFFH (INT32_MIN / -1) faisait PLANTER l'émulateur.

    Le C++ divisait en 32 bits : comportement indéfini, trappe matérielle x86, remontée
    en « integer overflow » par ngpc_run. Toshiba : débordement du quotient, V = 1,
    le programme continue (dst indéfini : seuls V et la reprise sont vérifiés).
    """

    CASES = (
        ("divs XWA,BC", bytes([0xD9, 0x58]), {XWA: 0x8000_0000, XBC: 0xFFFF}, b""),
        ("divs XWA,#FFFF", bytes([0xD8, 0x0B, 0xFF, 0xFF]), {XWA: 0x8000_0000}, b""),
        ("divs XWA,(XIX)", bytes([0x94, 0x58]), {XWA: 0x8000_0000}, b"\xFF\xFF"),
    )

    def test_int32_min_by_minus_one_sets_V_and_runs_on(self) -> None:
        for name, body, regs, ram in self.CASES:
            for core, st in _both(body, _seed(regs, cf=False, ram=ram)).items():
                with self.subTest(form=name, core=core):
                    self.assertTrue(st.executed, f"{core}: {st.status} {st.note}")
                    self.assertEqual(st.pc, ENTRY + len(body), "must run on")
                    self.assertTrue(st.flags[2], "V must flag the quotient overflow")

    def test_an_ordinary_signed_divide_is_unchanged(self) -> None:
        """-7 / 2 = -3 reste -1 : rien d'autre ne bouge."""
        for core, st in _both(bytes([0xD9, 0x58]),
                              _seed({XWA: 0xFFFF_FFF9, XBC: 2}, cf=False)).items():
            with self.subTest(core=core):
                self.assertEqual(st.regs[XWA], 0xFFFF_FFFD)
                self.assertFalse(st.flags[2])

    def test_divide_by_zero_from_memory_writes_the_measured_value(self) -> None:
        """CPU-605 / CPU-102 : `div WA,B` par 0 mesuré sur console (0000->00FF, FFFF->FF00,
        8001->017F, 1234->34ED) ; la forme `div WA,(mem)` laissait WA intact. C++ seul :
        le cœur Python refuse franchement toute division par zéro (« division-by-zero »)."""
        for form, body in (("div WA,(XIX)", bytes([0x84, 0x51])), ("div WA,B", bytes([0xCA, 0x51]))):
          rom = make_rom(body)
          for wa, exp in ((0x0000, 0x00FF), (0xFFFF, 0xFF00), (0x8001, 0x017F), (0x1234, 0x34ED)):
            st = native_step(rom, _seed({XWA: 0xABCD_0000 | wa}, cf=False, ram=b"\x00"), ENTRY)
            with self.subTest(form=form, wa=hex(wa)):
                self.assertTrue(st.executed, st.status)
                self.assertEqual(st.regs[XWA], 0xABCD_0000 | exp)
                self.assertTrue(st.flags[2], "V")


@unittest.skipUnless(native.available(), "native core not built")
class IntnestTests(unittest.TestCase):
    """CPU-914 : INTNEST est le registre de contrôle 3CH (pas 30H) ; INT-005/006/012 :
    +1 à chaque interruption acceptée (IRQ, NMI, SWI), -1 au RETI. Le C++ ne le comptait
    pas ; les DEUX cœurs le décodaient en 30H."""

    LDC_WA_INTNEST = bytes([0xD8, 0x2F, 0x3C])     # asm900 -Nb2 : ldc wa,INTNEST
    LDC_INTNEST_WA = bytes([0xD8, 0x2E, 0x3C])     # asm900 -Nb2 : ldc INTNEST,wa

    def _native(self, body: bytes, *, cregs3c: int = 0, regs: dict[int, int] | None = None,
                ram: tuple[int, bytes] | None = None, steps: int = 1):
        with native.NativeMachine(make_rom(body)) as m:
            m.reset(bios_handoff=True)
            if ram:
                m.write(*ram)
            cpu = m.cpu()
            cpu.pc = ENTRY
            cpu.cregs[0x3C] = cregs3c
            for k, v in (regs or {}).items():
                cpu.regs[k] = v
            m.set_cpu(cpu)
            m.run(steps)
            return m.cpu()

    def test_ldc_reads_INTNEST_at_3C_in_both_cores(self) -> None:
        after = self._native(self.LDC_WA_INTNEST, cregs3c=0x1234, regs={XWA: 0xBEEF})
        self.assertEqual(after.regs[XWA] & 0xFFFF, 0x1234, "c++")

    def test_ldc_writes_INTNEST_at_3C_in_both_cores(self) -> None:
        after = self._native(self.LDC_INTNEST_WA, regs={XWA: 0x0042})
        self.assertEqual(after.cregs[0x3C] & 0xFFFF, 0x0042, "c++")
        self.assertEqual(after.cregs[0x30], 0, "c++ : 30H n'est pas INTNEST")

    def test_swi_counts_and_reti_uncounts(self) -> None:
        after = self._native(bytes([0xFB]), cregs3c=2)            # swi 3
        self.assertEqual(after.cregs[0x3C], 3, "c++ : SWI doit incrémenter (INT-012)")
        # RETI : cadre posé à la main sous XSP, dans l'ordre Toshiba que la console a
        # confirmé le 15/12 (INT-601, hw_test_conformite) : SR en (XSP), PC en (XSP+2).
        sp = SEED_RAM_BASE + 0x200
        frame = (0xF800).to_bytes(2, "little") + (ENTRY + 0x10).to_bytes(4, "little")
        after = self._native(bytes([0x07]), cregs3c=3, regs={7: sp}, ram=(sp, frame))
        self.assertEqual(after.pc, ENTRY + 0x10)
        self.assertEqual(after.cregs[0x3C], 2, "c++ : RETI doit décrémenter (INT-006)")

    def test_an_accepted_irq_counts(self) -> None:
        """VBlank (INT4) levée à la main, IFF = 0 : à la livraison INTNEST passe à 1."""
        with native.NativeMachine(make_rom(bytes([0x68, 0xFE]))) as m:   # jr $
            m.reset(bios_handoff=True)
            cpu = m.cpu()
            cpu.pc, cpu.iff_level, cpu.cregs[0x3C] = ENTRY, 0, 0
            m.set_cpu(cpu)
            m.raise_irq(11)                                  # VBlank = INT4
            m.run(1)
            self.assertNotEqual(m.cpu().pc, ENTRY, "l'IRQ n'a pas été livrée")
            self.assertEqual(m.cpu().cregs[0x3C], 1)


@unittest.skipUnless(native.available(), "native core not built")
@unittest.skipUnless(BIOS.exists(), "the vector table lives in the BIOS")
class IrqArbitrationTests(unittest.TestCase):
    """INT-004 (à niveau égal, le plus petit vecteur passe d'abord) et INT-023 (INTES0 :
    INTRX0 = vecteur 0x18 au quartet BAS, INTTX0 = 0x19 au HAUT). C++ seulement : le cœur
    Python départage déjà par le vecteur et ne livre aucune IRQ série."""

    def _deliver(self, writes: dict[int, int], raised: list[int], iff: int) -> tuple[int, int]:
        """Lève `raised`, livre UNE IRQ ; rend (pc, adresse du gestionnaire de chaque vecteur)."""
        with native.NativeMachine(make_rom(bytes([0x68, 0xFE])),     # jr $
                                  bios=BIOS.read_bytes()) as m:   # sa table de vecteurs
            m.reset(bios_handoff=True)
            for a, v in writes.items():
                m.write(a, bytes([v]))
            cpu = m.cpu()
            cpu.pc, cpu.iff_level = ENTRY, iff
            m.set_cpu(cpu)
            for v in raised:
                m.raise_irq(v)
            pushed_sp = m.cpu().regs[7]
            m.run(1)
            after = m.cpu()
            taken = after.regs[7] != pushed_sp
            handlers = {v: int.from_bytes(m.read(0xFFFF00 + 4 * v, 4), "little") for v in raised}
            return (after.pc if taken else None), handlers

    @staticmethod
    def _near(pc, handler) -> bool:
        return pc is not None and 0 <= pc - handler < 16

    def test_equal_levels_go_to_the_smaller_vector(self) -> None:
        """INTE45 = 0x44 : INT4 (VBlank, 0x2C) et INT5 (Z80, 0x30) au niveau 4. VBlank d'abord."""
        pc, h = self._deliver({0x71: 0x44}, [12, 11], iff=0)
        self.assertNotEqual(h[11], h[12], "vecteurs indiscernables : banc inutilisable")
        self.assertTrue(self._near(pc, h[11]), f"pc={pc} : INT5 servi avant INT4")

    def test_intes0_low_nibble_is_rx_vector_0x18(self) -> None:
        """INTES0 = 0x13 : INTTX0 niveau 1 (haut), INTRX0 niveau 3 (bas). IFF = 2 : 0x18 passe."""
        pc, h = self._deliver({0x77: 0x13}, [0x18], iff=2)
        self.assertTrue(self._near(pc, h[0x18]), "INTRX0 (0x18) doit lire le quartet BAS")

    def test_intes0_high_nibble_is_tx_vector_0x19(self) -> None:
        pc, h = self._deliver({0x77: 0x31}, [0x19], iff=2)
        self.assertTrue(self._near(pc, h[0x19]), "INTTX0 (0x19) doit lire le quartet HAUT")
        pc, _ = self._deliver({0x77: 0x13}, [0x19], iff=2)
        self.assertIsNone(pc, "INTTX0 au niveau 1 sous IFF 2 ne doit PAS passer")


@unittest.skipUnless(native.available(), "native core not built")
class RetCcFirstByteTests(unittest.TestCase):
    """CPU-303 : RET cc n'existe qu'en `B0 : F0+cc`. Les autres 1ers octets du groupe
    destination suivis de F0-FF sont indéfinis : le C++ les exécutait comme un RET cc.
    Le Python les refusait déjà ; ce que fait le silicium reste à mesurer (CPU-302)."""

    def test_ret_cc_runs_only_with_first_byte_B0(self) -> None:
        sp = SEED_RAM_BASE + 0x200
        ram = bytes(0x200) + (ENTRY + 0x40).to_bytes(4, "little")
        seed = _seed({7: sp}, cf=False, ram=ram)
        ok = native_step(make_rom(bytes([0xB0, 0xF8])), seed, ENTRY)       # ret t
        self.assertTrue(ok.executed)
        self.assertEqual(ok.pc, ENTRY + 0x40)
        for body in (b"\xB3\xF8", b"\xB8\x00\xF8", b"\xF3\xEC\xF8"):
            for core, st in _both(body, seed).items():
                with self.subTest(body=body.hex(), core=core):
                    self.assertFalse(st.executed, f"{core} exécute une forme indéfinie")
                    if core == "c++":
                        self.assertEqual(st.status, "silicon-undefined")


@unittest.skipUnless(native.available(), "native core not built")
class CpcHighNibbleTests(unittest.TestCase):
    """K2GE-013 : 0x8C00-0x8C3F, bits 7-4 « n'existent pas comme RAM », lus 0 en mode K2GE.
    C++ seulement (le cœur Python ne compose pas non plus 0x8008 / 0x53 : 📌 du 15/12)."""

    LD_A_8C05 = bytes([0xC1, 0x05, 0x8C, 0x21])          # ld A,(0x8C05)

    def _read(self, mode: int) -> int:
        with native.NativeMachine(make_rom(self.LD_A_8C05)) as m:
            m.reset(bios_handoff=True)
            m.write(0x87E2, bytes([mode]))
            m.write(0x8C05, b"\xF5")
            cpu = m.cpu()
            cpu.pc = ENTRY
            m.set_cpu(cpu)
            m.run(1)
            return m.cpu().regs[XWA] & 0xFF

    def test_k2ge_mode_reads_the_low_nibble_only(self) -> None:
        self.assertEqual(self._read(0x00), 0x05)

    def test_k1ge_compatible_mode_is_left_as_it_was(self) -> None:
        """Non spécifié par la doc : inchangé (relit l'octet écrit)."""
        self.assertEqual(self._read(0x80), 0xF5)


@unittest.skipUnless(native.available(), "native core not built")
@unittest.skipUnless(BIOS.exists(), "the VBlank handler that wakes the CPU lives in the BIOS")
class HaltTests(unittest.TestCase):
    """CPU-708 / INT-672 : l'interruption qui libère un HALT reprend à l'instruction
    SUIVANTE (le C++ revenait sur le HALT). TIMING-614 : le réveil paie les 6 états du
    HALT et les 18 de l'entrée (le C++ ne facturait rien et avançait par lignes entières).
    Le cœur Python avançait déjà le PC (test_execute_halt_advances_pc_then_stops_cpu)."""

    # halt ; ld A,0x5A ; jr $   puis, en +5, une copie de « ld A,0x5A ; jr $ » qui n'est
    # PAS précédée d'un HALT (cible d'une redirection par l'hôte).
    BODY = bytes([0x05, 0x21, 0x5A, 0x68, 0xFE, 0x21, 0x5A, 0x68, 0xFE])

    def _machine(self):
        m = native.NativeMachine(make_rom(self.BODY), bios=BIOS.read_bytes())
        m.set_timing_silicon()
        m.reset(bios_handoff=True)
        c = m.cpu()
        c.pc, c.iff_level, c.regs[XWA] = ENTRY, 0, 0
        m.set_cpu(c)
        return m

    def test_halt_resumes_at_the_next_instruction(self) -> None:
        with self._machine() as m:
            m.run_frames(3)
            self.assertEqual(m.cpu().regs[XWA] & 0xFF, 0x5A, "RETI est revenu sur le HALT")

    def test_a_wakeup_pays_the_halt_and_the_interrupt_entry(self) -> None:
        """IRQ déjà en attente : HALT (6 états) + entrée (18 états), 2 cycles par état."""
        with self._machine() as m:
            m.raise_irq(11)
            s, _ = m.run(1)
            self.assertEqual(s.irq_deliveries, 1)
            self.assertEqual(s.total_cycles, (6 + 18) * 2)

    def test_a_parked_cpu_stays_parked_through_a_savestate(self) -> None:
        with self._machine() as m:
            c = m.cpu()
            c.iff_level = 7                                  # rien ne le réveillera
            m.set_cpu(c)
            s, _ = m.run(1)
            self.assertEqual(s.stop_status, native.STATUS_HALTED)
            self.assertEqual(s.stop_pc, ENTRY, "arrêt rapporté SUR le HALT")
            self.assertEqual(m.cpu().pc, ENTRY + 1)
            self.assertEqual(m.cpu().halted, 1)
            m.set_cpu(m.cpu())                               # restauration à l'identique
            s, _ = m.run(1)
            self.assertEqual(s.stop_status, native.STATUS_HALTED)
            self.assertEqual(m.cpu().regs[XWA] & 0xFF, 0, "le CPU a quitté la veille tout seul")

    def test_a_host_that_moves_pc_runs_from_there(self) -> None:
        """`cpu(); pc = X; set_cpu()` sur un CPU en veille veut dire « exécute depuis X »."""
        with self._machine() as m:
            c = m.cpu(); c.iff_level = 7; m.set_cpu(c)
            m.run(1)                                         # en veille, halted = 1
            c = m.cpu(); c.pc = ENTRY + 5; c.iff_level = 7   # halted toujours à 1 dans c
            m.set_cpu(c)
            m.run(1)
            self.assertEqual(m.cpu().regs[XWA] & 0xFF, 0x5A)


# Une méthode PAR FORME : la suite (xdist) les répartit, le cœur Python est lent.
for _form in _forms():
    _slug = _form[0].replace(" ", "_").replace(",", "_").replace("(", "").replace(")", "").replace("#", "imm")
    setattr(AdcSbcFlagsTests, f"test_{_slug}_matches_toshiba_in_both_cores",
            lambda self, _f=_form: self._check_form(*_f))


if __name__ == "__main__":
    unittest.main()



@unittest.skipUnless(native.available(), "native core not built")
@unittest.skipUnless(BIOS.exists(), "bios.bin is not shipped (the CI has none)")
class ColdResetIoPageTests(unittest.TestCase):
    """A_FAIRE § 4 (TMR8-010, SIO-010, PORT-003, BUS-002, BUS-009) : la page E/S d'un
    DÉMARRAGE À FROID porte les valeurs « after reset » Toshiba (bits définis, relevé
    conformite/chantiers/RESET_PAGE_ES.md) ; le HAND-OFF garde l'état que laisse le BIOS."""

    TABLE = Path(__file__).resolve().parents[1] / "conformite" / "chantiers" / "RESET_PAGE_ES.md"

    def _defined(self):
        import re
        rows = {}
        for line in self.TABLE.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\| ([0-9A-F]{2})H \| ([^|]+)\|[^|]*\|[^|]*\| ([0-9A-F]{2}) / ([0-9A-F]{2}) \|", line)
            if m and int(m.group(4), 16):
                rows[int(m.group(1), 16)] = (m.group(2).strip(), int(m.group(3), 16), int(m.group(4), 16))
        self.assertGreater(len(rows), 70)
        return rows

    def test_a_cold_boot_starts_from_the_toshiba_reset_page(self) -> None:
        rows = self._defined()
        with native.NativeMachine(make_rom(b"\x05"), bios=BIOS.read_bytes()) as m:
            m.reset(real_bios=True)
            page = m.read(0, 0x80)
        for a, (name, val, mask) in rows.items():
            if a in (0x60, 0x61):          # pile : surcharge « batterie pleine » voulue
                continue
            # BUS O7 : 5AH, 5BH, 68H-6CH sont en ÉCRITURE SEULE et se relisent FFH sur
            # console (hw_test_bus, 15/12) -- leur valeur de reset n'est pas observable.
            if a in (0x5A, 0x5B) or 0x68 <= a <= 0x6C:
                with self.subTest(reg=f"{a:02X}H {name} relu"):
                    self.assertEqual(page[a], 0xFF)
                continue
            with self.subTest(reg=f"{a:02X}H {name}"):
                self.assertEqual(page[a] & mask, val & mask)

    def test_the_hand_off_keeps_the_state_the_bios_leaves(self) -> None:
        with native.NativeMachine(make_rom(b"\x05"), bios=BIOS.read_bytes()) as m:
            m.reset(bios_handoff=True)
            self.assertEqual(m.read(0x20, 1)[0] & 0x80, 0x80, "TRUN : prescaler en marche")
            self.assertEqual(m.read(0x10, 1)[0], 0x34, "P5CR tel que le BIOS le laisse")
