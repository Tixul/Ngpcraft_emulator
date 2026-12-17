"""Le prescaler commun, la bascule TFF3 et l'horloge du port série -- d'après la doc.

  TMR8-005  UN prescaler pour les quatre timers : un timer démarré en cours de route
            compte au PROCHAIN FRONT COMMUN de sa prise, pas une période entière après
            son propre départ (le cœur tenait un accumulateur par timer).
  TMR8-016  TFFCR<FF3C> agit sur TFF3 à l'écriture : 01 la met à 1, 10 à 0, 00 l'inverse.
  TMR8-209  FF3IE permet la bascule ; FF3IS la donne au timer 2 (0) ou 3 (1) en 8 bits.
  SIO-016   prescaler arrêté (PRRUN = 0) : plus d'horloge de bauds, rien ne part.
  SIO-019   SC0MOD<SC1,0> = 00 : le port est cadencé par la coïncidence du timer 2.
  SIO-002   SC0CR<PE> = 1 ajoute un bit de parité à la trame de 8 bits (11 temps de bit).

Chaque test était ROUGE sur le cœur d'avant. TO3 est l'interruption du Z80 : TFF3 est
lue dans l'état auxiliaire (bit 0 de to3_half_periods).

  TMR8-210  le Z80 est interrompu quand TFF3 MONTE -- MESURÉ sur console
            (HW-test/hw_test_to3_z80, 17/12/2026, 6 passes identiques). Le cœur
            prenait le front descendant (convention, dans aucune doc) : rouge avant.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native
from oracle_tools.native_diff import make_rom

HLE_BIOS = Path(__file__).resolve().parents[1] / "hle_bios" / "bios_hle.bin"
TRUN, TREG0, T01MOD, TFFCR, TREG2, TREG3, T23MOD = 0x20, 0x22, 0x24, 0x25, 0x26, 0x27, 0x28
INTET01 = 0x73
IRQ_INTTX0 = 0x19
TIMER_BASE = 128            # phi-T1 en cycles (mesuré, ngpc_set_timer_base)
JR_SELF = b"\x68\xFE"


def _io(addr: int, value: int) -> bytes:
    return bytes((0x08, addr, value))            # ld (addr), value


def _machine(body: bytes = JR_SELF) -> native.NativeMachine:
    m = native.NativeMachine(make_rom(body), bios=HLE_BIOS.read_bytes())
    m.set_timing_silicon()
    m.reset(bios_handoff=True)
    return m


def _tff3(m: native.NativeMachine) -> int:
    return m.aux_state().to3_half_periods & 1


def _z80_int(m: native.NativeMachine) -> int:
    return m.aux_state().z80_int_pending


def _clear_z80_int(m: native.NativeMachine) -> None:
    st = m.aux_state()
    st.z80_int_pending = 0
    m.set_aux_state(st)


def _run_cycles(m: native.NativeMachine, cycles: int) -> None:
    done = 0
    while done < cycles:
        s, _ = m.run(1, record=False)
        done += s.total_cycles


def _cycles_to_inttx0(m: native.NativeMachine, setup_instrs: int, limit: int) -> int:
    m.run(setup_instrs, record=False)
    st = m.aux_state()
    st.irq_pending &= ~(1 << IRQ_INTTX0)
    m.set_aux_state(st)
    elapsed = 0
    while not (m.aux_state().irq_pending & (1 << IRQ_INTTX0)):
        s, _ = m.run(1, record=False)
        elapsed += s.total_cycles
        if elapsed > limit:
            return -1
    return elapsed


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class SharedPrescalerTests(unittest.TestCase):

    def test_a_timer_started_late_counts_on_the_next_common_edge(self) -> None:
        # Toshiba 3.8 / SNK 8Bit.txt : les prises sont les sorties d'UN compteur. Le
        # prescaler tourne depuis P cycles quand le timer 0 démarre sur phi-T1 avec
        # TREG0 = 1 : sa première coïncidence tombe au prochain multiple de 128, donc
        # P + D ≈ 128. Le cœur d'avant attendait 128 cycles À PARTIR DU DÉPART.
        with _machine() as m:
            st = m.aux_state()
            st.timer_clock[0] = 0                 # le prescaler repart de 0 ici
            m.set_aux_state(st)
            m.bus_write(TREG0, 1)
            m.bus_write(T01MOD, 0x01)             # timer 0 sur phi-T1
            m.bus_write(INTET01, 0x00)
            p = 0
            while not 40 <= p % TIMER_BASE <= 90:
                s, _ = m.run(1, record=False)
                p += s.total_cycles
            p %= TIMER_BASE
            m.bus_write(TRUN, 0x81)               # prescaler + timer 0
            d = 0
            while not (m.read(INTET01, 1)[0] & 0x08):
                s, _ = m.run(1, record=False)
                d += s.total_cycles
                self.assertLess(d, 1000, "INTT0 jamais levé")
            self.assertGreaterEqual(p + d, TIMER_BASE)
            self.assertLess(p + d, TIMER_BASE + 30,
                            f"phase {p}, première coïncidence {d} cycles après le départ")

    def test_stopping_the_prescaler_clears_it(self) -> None:
        # TMR8-004 : PRRUN = 0 remet le prescaler à zéro ET l'arrête. Relancé avec le
        # timer 0, la première coïncidence tombe une période pleine après la relance.
        with _machine() as m:
            m.bus_write(TREG0, 1)
            m.bus_write(T01MOD, 0x01)
            _run_cycles(m, 3 * TIMER_BASE + 60)
            m.bus_write(TRUN, 0x00)
            m.run(1, record=False)                # un tic avec PRRUN = 0
            self.assertEqual(m.aux_state().timer_clock[0], 0)
            m.bus_write(INTET01, 0x00)
            m.bus_write(TRUN, 0x81)
            d = 0
            while not (m.read(INTET01, 1)[0] & 0x08):
                s, _ = m.run(1, record=False)
                d += s.total_cycles
                self.assertLess(d, 1000, "INTT0 jamais levé")
            self.assertGreaterEqual(d, TIMER_BASE)
            self.assertLess(d, TIMER_BASE + 30)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class Tff3Tests(unittest.TestCase):

    def test_ff3c_sets_clears_and_inverts_the_flip_flop(self) -> None:
        with _machine() as m:
            self.assertEqual(m.aux_state().z80_running, 0)
            m.bus_write(TFFCR, 0xB0)              # 10 : à 0
            _clear_z80_int(m)
            m.bus_write(TFFCR, 0x70)              # 01 : à 1
            self.assertEqual(_tff3(m), 1)
            self.assertEqual(_z80_int(m), 1, "TO3 monte : le Z80 est interrompu (console, ligne E)")
            _clear_z80_int(m)
            m.bus_write(TFFCR, 0xB0)              # 10 : à 0 -> front descendant
            self.assertEqual(_tff3(m), 0)
            self.assertEqual(_z80_int(m), 0, "un front descendant n'interrompt pas le Z80")
            m.bus_write(TFFCR, 0x30)              # 00 : inversion
            self.assertEqual(_tff3(m), 1)
            m.bus_write(TFFCR, 0xF0)              # 11 : rien
            self.assertEqual(_tff3(m), 1)

    def test_the_z80_is_woken_by_the_rising_edge_as_on_the_console(self) -> None:
        # hw_test_to3_z80 : timer 3 arrêté, TFF3 mise à un niveau connu, puis départ du
        # timer. Console : partie de 1 -> 1re interruption après DEUX inversions
        # (10 391 cycles pour P = 5 120) ; partie de 0 -> après UNE (5 545). Idem après
        # 0CH (inversion, FF3IE coupé) puis FCH, la séquence des jeux.
        cases = (((0xBC, 0x7C), 2), ((0x7C, 0xBC), 1),
                 ((0x7C, 0x0C, 0xFC), 1), ((0xBC, 0x0C, 0xFC), 2))
        for writes, toggles in cases:
            with self.subTest(writes=[hex(w) for w in writes]), _machine() as m:
                m.bus_write(TREG3, 1)
                m.bus_write(T23MOD, 0x04)         # timer 3 sur phi-T1
                for w in writes:
                    m.bus_write(TFFCR, w)
                _clear_z80_int(m)
                st = m.aux_state()
                st.timer_clock[0] = 0             # prescaler en phase : 1 coincidence = 128
                m.set_aux_state(st)
                m.bus_write(TRUN, 0x88)
                d = 0
                while not _z80_int(m):
                    s, _ = m.run(1, record=False)
                    d += s.total_cycles
                    self.assertLess(d, 4 * TIMER_BASE, "le Z80 n'est jamais interrompu")
                self.assertEqual((d + TIMER_BASE // 2) // TIMER_BASE, toggles,
                                 f"1re interruption {d} cycles après le départ")

    def test_ff3ie_off_freezes_the_flip_flop(self) -> None:
        with _machine() as m:
            m.bus_write(TREG3, 1)
            m.bus_write(T23MOD, 0x04)             # timer 3 sur phi-T1
            m.bus_write(TFFCR, 0xDC)              # FF3C 11, FF3IE 0, FF3IS 1
            _clear_z80_int(m)
            before = _tff3(m)
            m.bus_write(TRUN, 0x88)
            _run_cycles(m, 20 * TIMER_BASE)
            self.assertEqual(_tff3(m), before, "FF3IE = 0 : TFF3 ne bascule pas")
            self.assertEqual(_z80_int(m), 0)
            m.bus_write(TFFCR, 0xFC)              # FF3IE 1
            _run_cycles(m, 20 * TIMER_BASE)
            self.assertEqual(_z80_int(m), 1, "FF3IE = 1 : le timer 3 fait battre TO3")

    def test_ff3is_zero_hands_the_flip_flop_to_timer_2(self) -> None:
        for tffcr, expect in ((0xEC, 1), (0xFC, 0)):
            with self.subTest(tffcr=hex(tffcr)), _machine() as m:
                m.bus_write(TREG2, 1)
                m.bus_write(T23MOD, 0x01)         # timer 2 sur phi-T1, 8 bits
                m.bus_write(TFFCR, tffcr)
                _clear_z80_int(m)
                m.bus_write(TRUN, 0x84)           # prescaler + timer 2 seul
                _run_cycles(m, 20 * TIMER_BASE)
                self.assertEqual(_z80_int(m), expect)


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class SerialClockTests(unittest.TestCase):

    def test_the_bios_hands_over_sc0cr_with_parity_on(self) -> None:
        # Console, hw_test_entry_page (16/12) : « 0050 12A06955 » -> SC0CR = A0H.
        with _machine() as m:
            self.assertEqual(m.read(0x51, 1)[0], 0xA0)

    def test_parity_adds_a_bit_to_the_frame(self) -> None:
        # 320 cycles par bit (BR0CR = 05H). 8N1 = 10 bits = 3 200 ; avec parité 11 = 3 520
        # (la mesure console SIO-023 : le BIOS laisse SC0CR = A0H, parité ACTIVE).
        got = {}
        for sc0cr in (0x00, 0x20):
            body = (_io(0x53, 0x05) + _io(0x51, sc0cr) + _io(0x52, 0x09)
                    + _io(0x50, 0xA5) + JR_SELF)
            with _machine(body) as m:
                got[sc0cr] = _cycles_to_inttx0(m, 4, 20_000)
        self.assertTrue(3_160 <= got[0x00] <= 3_260, got)
        self.assertTrue(3_480 <= got[0x20] <= 3_580, got)

    def test_no_baud_clock_while_the_prescaler_is_stopped(self) -> None:
        body = (_io(0x53, 0x05) + _io(0x51, 0x00) + _io(0x52, 0x09) + _io(TRUN, 0x00)
                + _io(0x50, 0xA5) + JR_SELF)
        with _machine(body) as m:
            self.assertEqual(_cycles_to_inttx0(m, 5, 20_000), -1,
                             "PRRUN = 0 : l'octet ne doit pas partir")
            m.bus_write(TRUN, 0x80)
            d = _cycles_to_inttx0(m, 0, 20_000)
            self.assertTrue(3_100 <= d <= 3_260, f"l'octet repart avec l'horloge : {d}")

    def test_timer_2_clocks_the_uart(self) -> None:
        # SC1,0 = 00 : SIOCLK = coïncidences du timer 2, 16 par bit.
        got = {}
        for treg2 in (1, 2):
            body = (_io(T23MOD, 0x01) + _io(TREG2, treg2) + _io(TRUN, 0x84)
                    + _io(0x51, 0x00) + _io(0x52, 0x08) + _io(0x50, 0xA5) + JR_SELF)
            with _machine(body) as m:
                got[treg2] = _cycles_to_inttx0(m, 6, 200_000)
        for treg2, d in got.items():
            want = 10 * 16 * treg2 * TIMER_BASE
            self.assertAlmostEqual(d, want, delta=want * 0.02, msg=str(got))


if __name__ == "__main__":
    unittest.main()
