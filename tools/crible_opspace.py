"""Etage 1 : chaque encodage valide d'une table opspace execute UN pas dans le coeur C++.
Releve : refus (UNIMPLEMENTED / UNKNOWN_OPCODE / TRUNCATED) et longueur decodee != longueur attendue.
usage: python -I crible_opspace.py <depot_emulateur> <opspace.tsv.z> <sortie.json>
"""
import sys, json, zlib, time, collections
from pathlib import Path

repo, ops, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(repo))
from core import native as N

CODE = 0x4800
RAMLO, RAMHI = 0x5000, 0x6800
NAMES = {0: "OK", 1: "HALTED", 10: "SILICON_BROKEN", 11: "SILICON_UNDEFINED", 12: "DIV0",
         13: "BIOS_SHUTDOWN", 14: "STACK_VIOL", 15: "WATCHDOG", 20: "UNKNOWN_OPCODE",
         21: "TRUNCATED", 22: "UNMAPPED", 30: "UNIMPLEMENTED", 41: "COUNT_REACHED"}
GAPS = {20, 21, 30}

rows = []
for line in zlib.decompress(ops.read_bytes()).decode().splitlines():
    f = line.split("\t")
    last = f[-1]
    if last.startswith("!"):
        continue
    kind = "canon" if last == "=" else "alt"
    rows.append((bytes.fromhex(f[0]), f[1], f[2], kind, f[3]))
if len(sys.argv) > 4:
    rows = rows[::int(sys.argv[4])]
print("encodages a tester:", len(rows), flush=True)

rom = N._probe_rom(0)

def fresh():
    m = N.NativeMachine(rom, dll=repo / "cpp" / "build" / "ngpc_core.dll")
    m.reset(bios_handoff=False)
    m.write(RAMLO, bytes(RAMHI - RAMLO))
    return m

m = fresh()
base = m.cpu()
def setcpu():
    c = N.CpuState.from_buffer_copy(bytes(base))
    ctypes_regs = [0x5800, 0x5404, 0x5A00, 0x5C00, 0x5E00, 0x6000, 0x6200, 0x6600]
    for i, v in enumerate(ctypes_regs):
        c.regs[i] = v
        for b in range(4):
            c.banks[b][i] = v
    c.pc = CODE
    c.rfp = 0
    c.iff_level = 7
    c.sr_raw = (base.sr_raw & ~0x7300) | (7 << 12)
    c.flags = 0
    m.set_cpu(c)

stats = collections.Counter()
gaps = collections.defaultdict(list)       # (mnem, statut) -> exemples
lenbad = collections.defaultdict(list)
recreate = 0
t0 = time.time()
for k, (bs, mnem, opnd, kind, note) in enumerate(rows):
    m.write(CODE, bs + b"\x00" * 8)
    setcpu()
    s, recs = m.run(1, record=True)
    st = recs[0].status if recs else s.stop_status
    if s.stop_status in GAPS:
        st = s.stop_status
    stats[(kind, NAMES.get(st, str(st)))] += 1
    if st in GAPS:
        gaps[(mnem, NAMES[st])].append((bs.hex(), opnd, kind))
    elif recs and st in (0, 1, 10, 11, 12, 22) and recs[0].raw_len and recs[0].raw_len != len(bs):
        lenbad[mnem].append((bs.hex(), opnd, kind, recs[0].raw_len))
    # machine salie hors RAM de travail -> on la refait
    dirty = (not recs) or recs[0].n_writes >= N.MAX_ACCESS or any(
        not (RAMLO <= recs[0].writes[i].address < RAMHI) for i in range(recs[0].n_writes))
    if dirty or st not in (0, 1, 12):
        m.close(); m = fresh(); recreate += 1
    if k % 50000 == 0:
        print(k, round(time.time() - t0, 1), "s", flush=True)

res = {
    "total": len(rows),
    "duree_s": round(time.time() - t0, 1),
    "machines_refaites": recreate,
    "statuts": {f"{a}/{b}": n for (a, b), n in sorted(stats.items())},
    "trous": {f"{a} [{b}]": {"n": len(v), "ex": v[:6]} for (a, b), v in sorted(gaps.items(), key=lambda x: -len(x[1]))},
    "longueur_fausse": {a: {"n": len(v), "ex": v[:6]} for a, v in sorted(lenbad.items(), key=lambda x: -len(x[1]))},
}
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("total", "duree_s", "machines_refaites", "statuts")}, indent=1))
print("familles de trous:", len(res["trous"]), " longueur fausse:", len(res["longueur_fausse"]))
