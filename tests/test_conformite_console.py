"""Registre de conformité (conformite/) -- ce que la CONSOLE a tranché le 2026-12-15.

ROM `hw_test_conformite` (512 Kio), flashée et photographiée sur une NGPC, passes 2 à 9
identiques ; source MES-CONF, faits [fait.silicium] du registre. Chaque test ci-dessous
était ROUGE sur le cœur d'avant ces mesures, et chacun cite le chiffre de la console :

  INT-601  trame d'interruption : SR en (XSP), PC en (XSP+2) -- l'ordre Toshiba
  CPU-211  POP F : les bits 5 et 3 de F n'existent pas (FFH relu D7H)
  CPU-213  le PC garde ses bits 24-31 après un RET, et CALL les empile (FF200D5DH)
  CPU-6xx  DIV non signé dont le quotient déborde : ce que laisse le silicium (ROM
           hw_test_div_overflow, 16/12) -- modèle `silicon_udiv` du cœur
  CPU-202/304  codes factices 01H, 04H, xx 1AH... : INTUNDEF (vecteur FFFF08H)
  INT-451  Vint suit la fenêtre : WBA.V + WSI.V + 1, plafonné à 152
  INT-454  RAS.V lit la ligne en préparation : ligne à l'écran + 1 (198 -> 0)
  DMA-102  aucun micro-DMA sous DI (IFF 7) ; la demande est gardée
  INT-672  une demande micro-DMA RÉVEILLE le HALT (contredit le fait d'origine)
  CPU-510  CPIR : 12 cycles par itération (6 ÉTATS), pas 6
  SIO-023  l'UART tourne sans câble ; INTTX0 ≈ 1 bit APRÈS le stop, un seul tampon
  PWR-407  chien de garde : 2^22 cycles, puis INTWD et extinction (tests dans
           test_hardware_safety.py)
  BIOS-307 hand-off : 0x6F83 = 40H, WDMOD = F0H ; réservées : 00H et 0CH lisent 00,
           les autres FFH
"""

from __future__ import annotations

import unittest
from pathlib import Path

from core import native
from oracle_tools.native_diff import ENTRY, make_rom

HLE_BIOS = Path(__file__).resolve().parents[1] / "hle_bios" / "bios_hle.bin"
XWA, XBC, XIY, XSP = 0, 1, 5, 7
IRQ_VBLANK = 11            # vecteur 0xFFFF2C
IRQ_INTT0 = 16             # vecteur 0xFFFF40
IRQ_INTTX0 = 0x19          # vecteur 0xFFFF64
STACK = 0x5800


def _machine(body: bytes, *, iff: int | None = None, regs: dict[int, int] | None = None,
             bios: bool = True) -> native.NativeMachine:
    m = native.NativeMachine(make_rom(body), bios=HLE_BIOS.read_bytes() if bios else None)
    m.set_timing_silicon()
    m.reset(bios_handoff=True)
    cpu = m.cpu()
    cpu.pc = ENTRY
    cpu.regs[XSP] = STACK
    if iff is not None:
        cpu.iff_level = iff
    for k, v in (regs or {}).items():
        cpu.regs[k] = v
    m.set_cpu(cpu)
    return m


def _u16(m: native.NativeMachine, a: int) -> int:
    return int.from_bytes(m.read(a, 2), "little")


def _u32(m: native.NativeMachine, a: int) -> int:
    return int.from_bytes(m.read(a, 4), "little")


@unittest.skipUnless(native.available(), "native core not built (cmake --build cpp/build)")
@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class ConsoleMeasuredTests(unittest.TestCase):

    # --- INT-601 ----------------------------------------------------------------
    def test_swi_frame_has_SR_on_top_and_PC_above_it(self) -> None:
        # Console : la trame lue au sommet commence par le SR (verdict 02 de la ROM).
        with _machine(b"\xFB", iff=3) as m:                     # swi 3
            m.run(1)
            xsp = m.cpu().regs[XSP]
            self.assertEqual(xsp, STACK - 6)
            self.assertEqual(_u32(m, xsp + 2), ENTRY + 1, "PC en (XSP+2)")
            sr = _u16(m, xsp)
            self.assertEqual((sr >> 12) & 7, 3, "SR en (XSP) : IFF de l'appelant")
            self.assertTrue(sr & 0x8000, "SR en (XSP) : SYSM")

    # --- CPU-211 ----------------------------------------------------------------
    def test_pop_f_cannot_set_bits_5_and_3(self) -> None:
        # Console : F relu D7H après POP F d'un FFH.
        with _machine(b"\x19\x68\xFE") as m:                    # pop f ; jr $
            m.write(STACK, bytes([0xFF, 0xFF]))
            m.run(1)
            self.assertEqual(m.cpu().flags, 0xD7)

    # --- CPU-213 ----------------------------------------------------------------
    def test_ret_keeps_pc_bits_24_31_and_call_pushes_them(self) -> None:
        # Console (_pc_probe) : RET vers FF000000H + étiquette, puis un CALL a empilé
        # FF200D5DH. L'adresse sur le bus reste 24 bits ; l'octet haut voyage.
        land = ENTRY + 1                       # call #24 sub (4 octets)
        sub = land + 4                         # pop xwa ; jr $
        body = (b"\x0E"
                + b"\x1D" + sub.to_bytes(3, "little")
                + b"\x58\x68\xFE")
        with _machine(body) as m:
            m.write(STACK, (0xFF000000 | land).to_bytes(4, "little"))
            m.run(1)                                            # ret
            cpu = m.cpu()
            self.assertEqual(cpu.pc, land, "le PC (bus) reste 24 bits")
            self.assertEqual(cpu.pc_hi, 0xFF)
            m.run(1)                                            # call #24 sub
            self.assertEqual(m.cpu().pc, sub)
            m.run(1)                                            # pop xwa
            self.assertEqual(m.cpu().regs[XWA], 0xFF000000 | sub)

    def test_pc_high_byte_rides_through_an_interrupt_frame(self) -> None:
        # Même règle pour la trame d'interruption (SWI) : 32 bits empilés en (XSP+2).
        land = ENTRY + 1
        with _machine(b"\x0E\xFB", iff=3) as m:              # ret ; swi 3
            m.write(STACK, (0xFF000000 | land).to_bytes(4, "little"))
            m.run(2)
            xsp = m.cpu().regs[XSP]
            self.assertEqual(_u32(m, xsp + 2), 0xFF000000 | (land + 1))

    # --- DIV : quotient qui déborde (console 2026-12-16) ---------------------------
    def test_div_overflow_leaves_what_the_console_leaves(self) -> None:
        # (XWA avant, BC, forme) -> XWA après, lus sur la console ; V = 1 partout.
        cases = [
            (0x12345678, 0x0002, b"\xD9\x50", 0x7ADAEDCF),   # div xwa,bc : le cas de la toolchain
            (0xFFFFFFFF, 0xFFFF, b"\xD9\x50", 0x00000001),   # quotient 10001 : tronqué exact
            (0x12345678, 0x1234, b"\xD9\x50", 0x0DA80004),   # quotient 10004
            (0x00001234, 0x0002, b"\xCB\x51", 0x000052F1),   # div wa,c (octet, CB 51) : 1234/02
        ]
        for xwa, bc, op, want in cases:
            with self.subTest(xwa=hex(xwa), bc=hex(bc), op=op.hex()):
                with _machine(op + b"\x68\xFE", regs={XWA: xwa, XBC: bc}) as m:
                    m.run(1)
                    cpu = m.cpu()
                    self.assertEqual(cpu.regs[XWA], want)
                    self.assertTrue(cpu.flags & 0x04, "V = 1")

    # --- DIVS : quotient qui déborde (console 2026-12-16, hw_test_divs_overflow) ------
    DIVS_CONSOLE = [
        # (XWA avant, BC, forme, XWA après) : les 10 lignes de la ROM + 80000000/FFFF.
        (0x12345678, 0x0002, b"\xD9\x58", 0x9F3ADB9F),   # divs xwa,bc
        (0xEDCBA988, 0x0002, b"\xD9\x58", 0x60C62461),
        (0x12345678, 0xFFFE, b"\xD9\x58", 0x9F3A2461),
        (0xEDCBA988, 0xFFFE, b"\xD9\x58", 0x60C6DB9F),
        (0x7FFFFFFF, 0x0003, b"\xD9\x58", 0xFFEA0007),
        (0x80000000, 0xFFFF, b"\xD9\x58", 0x00030003),
        (0x00001234, 0x0002, b"\xCB\x59", 0x00006CE4),   # divs wa,c (octet)
        (0x0000EDCC, 0x0002, b"\xCB\x59", 0x0000941C),
        (0x00001234, 0x00FE, b"\xCB\x59", 0x00006C1C),
        (0x00007F00, 0x0005, b"\xCB\x59", 0x0000BF0D),   # celle qui a fait tomber le 1er candidat
    ]

    def test_divs_overflow_leaves_what_the_console_leaves(self) -> None:
        for xwa, bc, op, want in self.DIVS_CONSOLE:
            with self.subTest(xwa=hex(xwa), bc=hex(bc), op=op.hex()):
                with _machine(op + b"\x68\xFE", regs={XWA: xwa, XBC: bc}) as m:
                    m.run(1)
                    cpu = m.cpu()
                    self.assertEqual(cpu.regs[XWA], want)
                    self.assertTrue(cpu.flags & 0x04, "V = 1")

    def test_divs_overflow_same_in_immediate_and_memory_forms(self) -> None:
        # Même chemin de données aux trois sites : divs xwa,#FFFE et divs xwa,(xbc).
        with _machine(b"\xD8\x0B\xFE\xFF\x68\xFE", regs={XWA: 0x12345678}) as m:
            m.run(1)
            self.assertEqual(m.cpu().regs[XWA], 0x9F3A2461)
        with _machine(b"\x91\x58\x68\xFE", regs={XWA: 0x7FFFFFFF, XBC: 0x5000}) as m:
            m.write(0x5000, (3).to_bytes(2, "little"))
            m.run(1)
            self.assertEqual(m.cpu().regs[XWA], 0xFFEA0007)

    def test_divs_that_fits_is_still_exact(self) -> None:
        for xwa, bc, op, want in [(0x00012345, 0x0004, b"\xD9\x58", 0x000148D1),
                                  (0xFFFFFF9C, 0x0007, b"\xD9\x58", 0xFFFEFFF2),
                                  (0x0000FF9C, 0x00F9, b"\xCB\x59", 0x0000FE0E)]:
            with self.subTest(xwa=hex(xwa)):
                with _machine(op + b"\x68\xFE", regs={XWA: xwa, XBC: bc}) as m:
                    m.run(1)
                    self.assertEqual(m.cpu().regs[XWA], want)
                    self.assertFalse(m.cpu().flags & 0x04)

    def test_div_that_fits_is_still_exact(self) -> None:
        with _machine(b"\xD9\x50\x68\xFE", regs={XWA: 0x00012345, XBC: 2}) as m:
            m.run(1)
            self.assertEqual(m.cpu().regs[XWA], 0x000191A2)
            self.assertFalse(m.cpu().flags & 0x04)

    # --- CPU-202 / CPU-304 ------------------------------------------------------
    def test_dummy_code_01_takes_INTUNDEF(self) -> None:
        # Console : le code factice éteint la console, par le gestionnaire INTUNDEF.
        with _machine(b"\x01\x68\xFE") as m:
            vector = _u32(m, 0xFFFF08)
            summary, _ = m.run(1)
            cpu = m.cpu()
            self.assertEqual(summary.stop_status, native.STATUS_COUNT_REACHED,
                             "un code factice n'arrête pas la machine")
            self.assertEqual(cpu.pc, vector)
            self.assertEqual(cpu.regs[XSP], STACK - 6)

    def test_register_group_dummy_second_byte_takes_INTUNDEF(self) -> None:
        with _machine(b"\xD8\x1A\x68\xFE") as m:               # D8 1A : factice
            vector = _u32(m, 0xFFFF08)
            m.run(1)
            self.assertEqual(m.cpu().pc, vector)
            self.assertEqual(_u32(m, m.cpu().regs[XSP] + 2), ENTRY + 2)

    # --- MEM-803 : relecture des E/S (hw_test_io_readback v3, console 16/12) -------
    # Chaque registre : écrire 00, relire ; écrire la 2e valeur (FF ; 66 en 70H-7AH,
    # 7F en 3AH dont le bit 7 GÈLE la console), relire. Valeurs relevées sur la console.
    _IORB = (
        [(0x20, 0xFF, 0x70, 0xFF), (0x24, 0xFF, 0x00, 0xFF), (0x25, 0xFF, 0xCC, 0xFF),
         (0x28, 0xFF, 0x00, 0xFF), (0x29, 0xFF, 0xFC, 0xFF), (0x3A, 0x7F, 0x7F, 0x7F),
         (0x52, 0xFF, 0x00, 0xFF), (0x53, 0xFF, 0x40, 0xFF)]
        + [(r, 0xFF, 0xFF, 0xFF) for r in (0x22, 0x23, 0x26, 0x27)]
        + [(r, 0xFF, 0xFF, 0xFF) for r in list(range(0x30, 0x3A)) + list(range(0x40, 0x4A))]
        + [(r, 0xFF, 0xFF, 0xFF) for r in range(0x54, 0x58)]
        + [(r, 0x66, 0x77, 0x77) for r in range(0x70, 0x7B)]
    )

    def test_io_registers_read_back_what_the_console_reads(self) -> None:
        body = bytearray()
        out = 0x5000
        for i, (reg, second, _, _) in enumerate(self._IORB):
            for k, value in enumerate((0x00, second)):
                body += bytes([0xF1, reg, 0x00, 0x00, value])          # ld (reg),value
                body += bytes([0xC1, reg, 0x00, 0x21])                 # ld A,(reg)
                dst = out + 2 * i + k
                body += bytes([0xF1, dst & 0xFF, dst >> 8, 0x41])      # ld (dst),A
        body += b"\x68\xFE"                                           # jr $
        with _machine(bytes(body), iff=7) as m:
            m.run(3 * 2 * len(self._IORB) + 4)
            got = m.read(out, 2 * len(self._IORB))
        for i, (reg, _, after00, after2) in enumerate(self._IORB):
            self.assertEqual((got[2 * i], got[2 * i + 1]), (after00, after2), f"registre {reg:02X}H")

    # --- MEM-805 : 50H, 51H, 60H-67H, 6DH (même ROM, même relevé) ---------------
    def test_status_and_result_registers_ignore_what_the_cpu_writes(self) -> None:
        # Console : SC0BUF relit le tampon de RÉCEPTION quoi qu'on y écrive (12 12 12,
        # câble débranché) ; SC0CR FF -> E3 (bits 4-2 d'erreur jamais écrits) ; ADREG
        # inchangés après 00 puis FF ; ADMOD DB -> 1B (bits 7-6 d'état jamais écrits).
        # Le cœur rendait l'octet écrit : 50H relisait FF, 51H FF, 60H FF, 6DH DB.
        regs = [0x6D, 0x50, 0x51] + list(range(0x60, 0x68))         # 6DH d'abord : lire 61H efface EOCF
        body = bytearray()
        out = 0x5000
        for i, reg in enumerate(regs):
            for k, value in enumerate((0x00, 0xDB if reg == 0x6D else 0xFF)):
                body += bytes([0xF1, reg, 0x00, 0x00, value])          # ld (reg),value
                body += bytes([0xC1, reg, 0x00, 0x21])                 # ld A,(reg)
                dst = out + 2 * i + k
                body += bytes([0xF1, dst & 0xFF, dst >> 8, 0x41])      # ld (dst),A
        body += b"\x68\xFE"                                           # jr $
        with _machine(bytes(body), iff=7) as m:
            m.write(0x60, bytes([0x7F, 0xA9, 0xFF, 0xF1, 0x3F, 0x4A, 0xBF, 0x1F]))
            m.write(0x6D, bytes([0x80]))                               # EOCF : un résultat prêt
            m.run(3 * 2 * len(regs) + 4)
            got = m.read(out, 2 * len(regs))
        want = {0x50: (0x00, 0x00), 0x51: (0x00, 0xE3), 0x6D: (0x80, 0x9B)}
        adreg = [0x7F, 0xA9, 0xFF, 0xF1, 0x3F, 0x4A, 0xBF, 0x1F]
        for i, reg in enumerate(regs):
            exp = want.get(reg) or (adreg[reg - 0x60],) * 2
            self.assertEqual((got[2 * i], got[2 * i + 1]), exp, f"registre {reg:02X}H")

    # --- K2GE-225 : les palettes, « toujours 0 WAIT » (doc K2GE) --------------------
    def _store_costs(self, targets: list[int]) -> list[int]:
        body = bytearray(b"\x68\xFE")                                # jr $ (attente)
        for a in targets:
            body += bytes([0xF1, a & 0xFF, a >> 8, 0x41])             # ld (a),A
        body += b"\x68\xFE"
        with _machine(bytes(body), iff=7) as m:
            for _ in range(200_000):
                m.run(1, record=False)
                if m.aux_state().scanline == 20:
                    break
            cpu = m.cpu()
            cpu.pc = ENTRY + 2
            m.set_cpu(cpu)
            return [m.run(1, record=False)[0].total_cycles for _ in targets]

    def test_a_palette_write_in_active_display_costs_what_a_ram_write_costs(self) -> None:
        # Le cœur facturait vram_wait (4) aux palettes 0x8200-0x83FF comme à la VRAM,
        # sans mesure ; la doc K2GE dit 0 attente. La VRAM (0xA000) garde son frein.
        # Huit écritures de suite par cible, puis une en RAM : le frein d'une écriture
        # se paie en partie à l'instruction suivante (recouvrement de la file).
        def cost(a: int) -> int:
            return sum(self._store_costs([0x5000] + [a] * 8 + [0x5000])[1:])
        ram, pal, pal2, vram = cost(0x5000), cost(0x8200), cost(0x83FE), cost(0xA000)
        self.assertEqual(pal, ram)
        self.assertEqual(pal2, ram)
        self.assertGreater(vram, ram)

    # --- INT-451 ----------------------------------------------------------------
    def _vint_line(self, wba_v: int, wsi_v: int) -> int:
        with _machine(b"\x68\xFE", iff=7) as m:                 # jr $, tout masqué
            m.write(0x8003, bytes([wba_v]))
            m.write(0x8005, bytes([wsi_v]))
            m.run_frames(2)
            st = m.aux_state()
            st.irq_pending &= ~(1 << IRQ_VBLANK)
            m.set_aux_state(st)
            for _ in range(200_000):
                m.run(1, record=False)
                st = m.aux_state()
                if st.irq_pending & (1 << IRQ_VBLANK):
                    return st.scanline
            self.fail("aucun Vint")

    def test_vint_follows_the_window(self) -> None:
        # Console : fenêtre de 80 lignes -> gestionnaire entré ligne 83 ; plein écran ->
        # 154 (71 lignes d'écart). Le Vint lui-même : WBA.V + WSI.V + 1, plafond 152.
        self.assertEqual(self._vint_line(0, 80), 81)
        self.assertEqual(self._vint_line(0, 152), 152)
        self.assertEqual(self._vint_line(10, 40), 51)

    # --- INT-454 : RAS.V lit la ligne EN PRÉPARATION (console 16/12) -------------
    def test_rasv_reads_one_line_ahead_of_the_screen(self) -> None:
        # hw_test_io_readback v3 : un gestionnaire VBlank lit 83 avec une fenêtre de 80
        # lignes (Vint au début de la ligne 81) ; un H-INT à l'ouverture de la ligne 7
        # lit 8 (console et NeoPop). Le numéro avance d'une ligne, pas l'événement.
        with _machine(b"\x68\xFE", iff=7) as m:
            m.write(0x8003, bytes([0]))
            m.write(0x8005, bytes([80]))
            m.run_frames(2)
            seen = {}
            for _ in range(200_000):
                m.run(1, record=False)
                line = m.aux_state().scanline
                seen[line] = m.read(0x8009, 1)[0]
                if len(seen) == 199:
                    break
        self.assertEqual(seen[81], 82)
        self.assertEqual(seen[7], 8)
        self.assertEqual(seen[198], 0)
        self.assertEqual(max(seen.values()), 198)

    # --- DMA-102 / INT-672 ------------------------------------------------------
    def _armed_dma(self, body: bytes, iff: int) -> native.NativeMachine:
        m = _machine(body, iff=iff)
        m.write(0x0024, bytes([0x00]))                          # T01MOD : T0 <- TI0
        m.write(0x0022, bytes([0x01]))                          # TREG0 : 1 impulsion
        cpu = m.cpu()
        cpu.cregs[0x00] = 0x6000                                 # DMAS0
        cpu.cregs[0x10] = 0x6800                                 # DMAD0
        cpu.cregs[0x20] = 0xFFFF                                 # DMAC0
        cpu.cregs[0x22] = 0x08                                   # DMAM0 : octet, source++
        m.set_cpu(cpu)
        m.write(0x007C, bytes([IRQ_INTT0]))                      # DMA0V = INTT0
        m.write(0x0020, bytes([0x81]))                           # TRUN
        return m

    def test_no_micro_dma_under_DI(self) -> None:
        # Console : 0 transfert pendant une boucle sous DI, puis servi à l'EI.
        with self._armed_dma(b"\x68\xFE", iff=7) as m:
            before = m.cpu().cregs[0x00]
            m.run_frames(2)
            self.assertEqual(m.cpu().cregs[0x00], before, "aucun transfert sous IFF 7")
            cpu = m.cpu()
            cpu.iff_level = 6
            m.set_cpu(cpu)
            m.run_frames(1)
            self.assertGreater(m.cpu().cregs[0x00], before, "servi une fois l'IFF ouvert")

    def test_a_micro_dma_request_wakes_the_HALT(self) -> None:
        # Console : HALT entré ligne 2, timer 0 + DMA armés -> réveillé ligne 3, un
        # transfert fait, et le CPU repart APRÈS le HALT sans interruption CPU.
        with self._armed_dma(b"\x05\x00\x68\xFE", iff=6) as m:  # halt ; nop ; jr $
            m.run(1)                                             # le HALT
            before = m.cpu().cregs[0x00]
            m.run_frames(1)
            cpu = m.cpu()
            self.assertFalse(cpu.halted, "la demande micro-DMA a réveillé le HALT")
            self.assertGreater(cpu.cregs[0x00], before)
            self.assertIn(cpu.pc, (ENTRY + 2, ENTRY + 1), "reparti dans le programme")

    # --- CPU-510 ----------------------------------------------------------------
    def _cpir_cycles(self, n: int) -> int:
        with _machine(b"\x85\x15\x68\xFE",                      # cpir A,(XIY+)
                      regs={XWA: 0xFF, XBC: n, XIY: 0x6000}) as m:
            m.write(0x6000, bytes(64))                           # jamais égal à A
            _, rec = m.run(1)
            return rec[0].cycles

    def test_cpir_costs_12_cycles_an_iteration(self) -> None:
        # Console : 11,5 cycles par itération mesurés ; le catalogue : 6n + 1 ÉTATS.
        self.assertEqual(self._cpir_cycles(8) - self._cpir_cycles(4), 4 * 12)

    # --- SIO-023 ----------------------------------------------------------------
    def test_uart_runs_without_a_cable_and_INTTX0_comes_after_the_stop(self) -> None:
        # Console, SANS câble : écriture SC0BUF -> INTTX0 = 3 621..3 665 cycles, dont
        # ~140 de latence du gestionnaire ; trame 10 bits = 3 200 ; + 1 bit = 3 520.
        body = (b"\x08\x53\x05"         # BR0CR = 05H (phi-T0 / 5 : 320 cycles/bit)
                b"\x08\x52\x09"         # SC0MOD : UART 8 bits, générateur de bauds
                b"\x08\x50\xA5"         # SC0BUF
                b"\x68\xFE")
        with _machine(body, iff=7) as m:
            m.run(3, record=False)
            st = m.aux_state()
            st.irq_pending &= ~(1 << IRQ_INTTX0)
            m.set_aux_state(st)
            elapsed = 0
            while not (m.aux_state().irq_pending & (1 << IRQ_INTTX0)):
                s, _ = m.run(1, record=False)
                elapsed += s.total_cycles
                self.assertLess(elapsed, 10_000, "INTTX0 jamais levé sans câble")
            # Ce test mesure jusqu'au VERROU de la demande ; la console, jusqu'à l'entrée
            # dans le gestionnaire (~140 cycles de plus). 3 621..3 665 - 140 = 3 481..3 525 :
            # la fenêtre ci-dessous est celle-là, à ±20 cycles (le cœur donne 3 504).
            self.assertGreater(elapsed, 3_460)
            self.assertLess(elapsed, 3_545)

    # --- BIOS-307 et page d'E/S au hand-off --------------------------------------
    def test_handoff_values_read_on_the_console(self) -> None:
        with _machine(b"\x68\xFE") as m:
            self.assertEqual(m.read(0x6F83, 1)[0], 0x40, "0x6F83 : bit 6 posé par le BIOS")
            self.assertEqual(m.read(0x006E, 1)[0], 0xF0, "WDMOD")
            for a in (0x00, 0x0C):
                self.assertEqual(m.read(a, 1)[0], 0x00, f"{a:02X}H")
            for a in (0x02, 0x03, 0x05, 0x07, 0x08, 0x0A, 0x0B, 0x0E, 0x0F, 0x14, 0x1C,
                      0x1D, 0x21, 0x2A, 0x2B, 0x3B, 0x4A, 0x4B, 0x4F, 0x59):
                self.assertEqual(m.read(a, 1)[0], 0xFF, f"{a:02X}H réservée")

    # --- l'état sauvegardé porte le chien de garde et le Vint --------------------
    def test_the_watchdog_counter_survives_a_snapshot(self) -> None:
        with _machine(b"\x68\xFE") as m:
            m.run_frames(10)
            saved = bytes(m.aux_state())
            st = native.AuxState.from_buffer_copy(saved)
            self.assertNotEqual(st.wd_vint & 0x3FFFFF, 0, "compteur dans l'état")
            m.run_frames(5)
            m.set_aux_state(native.AuxState.from_buffer_copy(saved))
            self.assertEqual(bytes(m.aux_state()), saved)


@unittest.skipUnless(HLE_BIOS.is_file(), "hle_bios/bios_hle.bin missing")
class HleComIffTests(unittest.TestCase):
    """COMINIT et COMONRTS ne touchent pas au masque (retail 0xFF2BBD, 0xFF2D27) ;
    l'`ei 6` du BIOS de détail est dans COMOFFRTS (0xFF2D33). Le HLE l'avait à
    l'envers, et le masque laissé à 6 bloquait le VBlank de tout appelant direct."""

    @unittest.skipUnless(native.available(), "native core not built")
    def test_a_direct_COMINIT_call_keeps_the_callers_mask(self) -> None:
        # ldf 3 ; ld XIX,(0xFFFE40) ; call (XIX) via push/ret, comme le SDK : on
        # appelle simplement la cible lue dans la table.
        with _machine(b"\x68\xFE", iff=0) as m:
            target = _u32(m, 0xFFFE00 + 4 * 0x10)
            cpu = m.cpu()
            cpu.pc = target
            cpu.regs[XSP] = STACK - 4
            m.set_cpu(cpu)
            m.write(STACK - 4, ENTRY.to_bytes(4, "little"))      # adresse de retour
            for _ in range(200):
                m.run(1, record=False)
                if m.cpu().pc == ENTRY:
                    break
            self.assertEqual(m.cpu().pc, ENTRY, "COMINIT est revenu")
            self.assertEqual(m.cpu().iff_level, 0)


if __name__ == "__main__":
    unittest.main()
