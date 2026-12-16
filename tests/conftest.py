"""Keep the test suite out of the user's console.

⛔ THE DAMAGE THIS PREVENTS, and it is not hypothetical -- it happened while writing
the tests next to this file. `saves/system.ram` is the COIN CELL: the language, the
colour theme and the clock the player set on the BIOS's own setup screen. Any test that
boots the real BIOS and then stops it goes through `commit_system_ram`, which writes
that file for real. A test only ticks a handful of frames, so what it commits is a
half-initialised BIOS page -- and the next hand-off boot restores that page as its
baseline. MEASURED: with the file a test had just written, `test_link_play` came up with
an entirely black framebuffer; move the file aside and the same tests pass.

So the suite writes a throwaway coin cell instead. Both names are patched because they
are two references to the same path: `core.native_session` owns it, and `ngpc_shell`
imported it under its own name at module load, so patching one leaves the other pointing
at the player's file.

Autouse and suite-wide on purpose. This is not a property of the tests that happen to
boot a BIOS today -- it is a property of booting one at all, and the next test to do it
should not have to know.
"""

from __future__ import annotations

import sys

import pytest

# Qt-free on purpose: this file is imported for EVERY test, including the ones that run
# with no PyQt6 installed (the UI tests skip themselves with `importorskip`). Importing
# the shell here would turn a missing PyQt6 from "some tests skip" into "collection
# fails", on every platform -- and the Linux CI runner is the one where Qt's shared
# libraries are least likely to all be present. `core.native_session` has no Qt in it.
import core.native_session as ns


@pytest.fixture(autouse=True)
def _sandbox_the_coin_cell(tmp_path, monkeypatch):
    cell = tmp_path / "system.ram"
    clock = tmp_path / "system.rtc"
    monkeypatch.setattr(ns, "SYSTEM_RAM_PATH", cell, raising=False)
    monkeypatch.setattr(ns, "SYSTEM_RTC_PATH", clock, raising=False)
    # The shell took its OWN references at import time (`SYSTEM_RAM_PATH as
    # _SYSTEM_RAM`), and `start_bios` / `stop` use THOSE -- patching only the module
    # above would leave the console-boot path writing the player's file. Looked up in
    # `sys.modules` rather than imported: a test that uses the shell has already
    # imported it (module level, during collection), and one that has not needs nothing
    # from it.
    shell = sys.modules.get("ngpc_shell")
    if shell is not None:
        monkeypatch.setattr(shell, "_SYSTEM_RAM", cell, raising=False)
        monkeypatch.setattr(shell, "_SYSTEM_RTC", clock, raising=False)
    yield


@pytest.fixture(autouse=True)
def _sandbox_the_catalogue(tmp_path, monkeypatch):
    """The online catalogue's files -- its lists, the installed patches and which game
    they belong to, the library fingerprints -- go to a throwaway folder. Otherwise a
    patch the developer installed for real would be applied to every game a test
    boots, and a test could write into the player's registry. (Network: see
    NGPCRAFT_NO_CATALOGUE_NET in the root conftest.) Qt-free modules, like `ns`."""
    import ngpc_catalogue
    import ngpc_patches
    root = tmp_path / "catalogue-data"
    monkeypatch.setattr(ngpc_catalogue, "default_store",
                        lambda: ngpc_catalogue.Store(root / "catalogue"))
    monkeypatch.setattr(ngpc_patches, "default_registry",
                        lambda: ngpc_patches.Registry(root / "patches"))
    monkeypatch.setattr(ngpc_patches, "default_fingerprints",
                        lambda: ngpc_patches.Fingerprints(root / "catalogue" / "fingerprints.json"))
    yield


@pytest.fixture(autouse=True)
def _no_internet_for_the_host_card(monkeypatch):
    """La fiche d'adresse de l'hote ne sort PAS sur internet pendant les tests.

    ⛔ `HostInfoDialog` demande l'IP publique a api.ipify.org & co (3 services, 4 s
    chacun). En local ca repond en un clin d'oeil; sur le runner Windows de la CI, le
    `connect` reste bloque -- et c'est le seul fil qui differe entre les deux runs ou la
    suite est morte a ~65 % (« Windows fatal exception: access violation » pendant
    `test_closing_the_address_card_keeps_the_host_listening`, un fil dans
    `socket.create_connection`). Un test n'a rien a attendre d'un service tiers: sa
    reponse ne se verifie pas, et sa lenteur deplace tout le reste du banc.

    Sans Qt, comme ci-dessus: on n'importe `ngpc_lobby` que si Qt est deja la (le shell
    charge, ou le module lui-meme). ⚠️ `sys.modules` seul ne suffit PAS: le shell
    importe la fiche a la demande, dans `_show_host_info` -- un fichier de test lance
    seul n'aurait encore jamais charge `ngpc_lobby`, et la fiche serait sortie sur le
    reseau quand meme.
    """
    lobby = sys.modules.get("ngpc_lobby")
    if lobby is None and "ngpc_shell" in sys.modules:
        import ngpc_lobby as lobby
    if lobby is not None:
        monkeypatch.setattr(lobby, "_public_ip", lambda timeout=4.0: "", raising=False)
    yield


# --------------------------------------------------------------------------- #
# ⛔ LE CŒUR PYTHON EST GELÉ (Tixul, 16/12/2026)
# --------------------------------------------------------------------------- #
# Les jeux ne tournent que sur le cœur C++ (application, Android, libretro, web, Studio,
# MCP : aucun repli Python). La partie EXÉCUTION du Python -- core/cpu, execute, memory,
# machine, fetch, run_steps, run_until, step, timers, adc, flash, apu, savestate,
# frame_timing (le modèle d'exécution ; ses deux constantes restent lues),
# emulator_session, engine_bridge, trace*, event_log*, goldens, quirks, ngpc_emu.py,
# ngpc_emu_ui_qt.py -- ne reçoit plus aucune correction. Son seul rôle restant était
# de servir de second avis, et il ne voyait pas les erreurs communes aux deux cœurs
# (INTNEST faux dans les deux) ; ce qui fait foi désormais, ce sont les mesures console
# (hw_calibration/, ROM de banc) et la doc Toshiba (conformite/).
#
# Les tests qui ne vérifient QUE ce Python (ou la parité C++/Python) sont marqués
# `python_gele` et NE TOURNENT PLUS par défaut. Ils restent là, lançables :
#     pytest --python-gele                (tout, gelés compris)
#     pytest --python-gele -m python_gele (seulement eux)
# Restent entretenus et testés : le décodeur (core/decode.py, débogueur), le rendu
# (core/renderer.py, core/k2ge.py), et tout ce que l'application importe.
#
# Ajouter ici un test qui ne vérifierait que le Python ? Non : on ne le corrige plus.
_PYTHON_GELE_FICHIERS = frozenset({
    "test_adc.py", "test_apu_t6w28.py", "test_atlas.py", "test_bios_hle.py",
    "test_breakpoints.py", "test_checkpoints.py", "test_cli_payloads.py", "test_cpu.py",
    "test_cycle_accounting.py", "test_emulator_session.py", "test_engine_bridge.py",
    "test_event_log.py", "test_event_log_profile.py", "test_eventlog_goldens.py",
    "test_execute.py", "test_fetch.py", "test_flash.py", "test_frame_diff_goldens.py",
    "test_frame_timing.py", "test_frame_timing_bus.py", "test_frame_timing_cycles.py",
    "test_frame_timing_executor.py", "test_frame_timing_irq.py", "test_irq_delivery.py",
    "test_machine.py", "test_memory.py", "test_memory_dump_cli.py",
    "test_micro_rom_golden_corpus.py", "test_native_diff.py", "test_quirks.py",
    "test_registers_cli.py", "test_run_steps.py", "test_run_until.py",
    "test_savestate.py", "test_seed_presets.py", "test_sessions.py", "test_step.py",
    "test_timers.py", "test_trace.py", "test_trace_exec.py", "test_watchpoints.py",
})
# Fichiers mixtes : seule leur moitié Python est gelée (fichier, préfixe du nom du test).
_PYTHON_GELE_TESTS = (
    ("test_apu_native.py", "test_native_chip_agrees_with_the_python_oracle"),
    ("test_hie_gates_hblank_ti0.py", "test_python_"),
    ("test_native_core.py", "NativeCoreBindingTests::test_power_on_memory_is_byte_identical_to_the_python_core"),
    ("test_second_rom_chip.py", "test_python_reference_maps_the_second_die_at_0x800000"),
    ("test_second_rom_chip.py", "test_small_carts_keep_the_window_unmapped"),
    ("test_secondary_byte_rcode.py", "PythonReferenceResolvesTheSameCodes::"),
    ("test_user_vector_table.py", "test_python_core_seeds_every_slot_from_the_bios"),
    ("test_user_vector_table.py", "test_the_default_handler_is_a_reti"),
    ("test_user_vector_table.py", "test_the_timers_see_the_power_on_io_page_not_a_phantom_zero"),
)


def pytest_addoption(parser):
    parser.addoption("--python-gele", action="store_true", default=False,
                     help="lancer aussi les tests du coeur Python GELE (exclus par defaut)")


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "python_gele: ne verifie que le coeur Python gele (exclu par defaut)")


def _est_python_gele(item) -> bool:
    fichier = item.path.name
    if fichier in _PYTHON_GELE_FICHIERS:
        return True
    reste = item.nodeid.split("::", 1)[1] if "::" in item.nodeid else ""
    return any(fichier == f and reste.startswith(p) for f, p in _PYTHON_GELE_TESTS)


def pytest_collection_modifyitems(config, items):
    gele = [it for it in items if _est_python_gele(it)]
    for it in gele:
        it.add_marker(pytest.mark.python_gele)
    if config.getoption("--python-gele") or not gele:
        return
    garde = [it for it in items if not _est_python_gele(it)]
    config.hook.pytest_deselected(items=gele)
    items[:] = garde
