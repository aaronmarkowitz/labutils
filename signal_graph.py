#!/usr/bin/env python3
"""signal_graph.py - trace signals through the front-end models and list what NDS2 records.

Uses the .mdl parser of mdl_to_adl.py. Read-only. Run on worker1 with the cds-testing python.

  signal_graph.py up   POLES_E3                 what feeds this block, back to ADC / oscillators
  signal_graph.py down PARTICLE_SPIN            what this block feeds, out to the DAC
  signal_graph.py up   POLES_E3 --gps 1467408000   only paths open at that time (gains, switches)
  signal_graph.py show PARTICLE_LO              neighbours and every recorded channel of one block
  signal_graph.py channels [REGEX] [--dq]       Y1:DMD and Y1:AUX channels on NDS2 with rates
  signal_graph.py --self-test

Y1:RDS is another experiment: --all lists its channels too, --model y1rds traces it.
--nds adds recorded channels to each line of up/down.
Matrix elements are NAME_row_col: row = output, column = input.
Limits: math blocks (product, switch, atan2) pass every input to every output. EPICS writes are
followed, EPICS reads are sources. The .mdl on disk is the current one: for an old record, check
that the model was not rebuilt since.
"""
import argparse
import os
import re
import sys
from collections import defaultdict

from mdl_to_adl import MdlParser

MDL_DIR = "/opt/rtcds/userapps/mastqg"
NDS = ("192.168.1.11", 8088)
MATRIX = ("cdsFiltMuxMatrix", "cdsRampMuxMatrix", "cdsMuxMatrix")
NAMED = ("cdsFilt", "cdsOsc", "cdsOscSetPhase", "cdsEzCaRead", "cdsEzCaWrite", "cdsEpicsBinIn")


class Graph:
    """Nodes are (block path, 'i'|'o', port, lane); lane > 0 only on mux/matrix vectors."""

    def __init__(self, system, prefix):
        self.prefix = prefix
        self.next, self.prev = defaultdict(list), defaultdict(list)
        self.label = {}      # node -> name shown to the reader
        self.base = {}       # block path -> channel base, without prefix
        self._walk(system, ())
        for path, name in list(self.base.items()):   # EPICS writes drive the block that owns the channel
            if self.tag.get(path) != "cdsEzCaWrite":
                continue
            own = [p for p, b in self.base.items() if name.startswith(b + "_") and p != path]
            if own:
                dst = max(own, key=lambda p: len(self.base[p]))
                for n in [n for n in self.nodes if n[0] == dst and n[1] == "o"]:
                    self._edge((path, "i", 1, 0), n)

    def _edge(self, a, b):
        if b not in self.next[a]:
            self.next[a].append(b)
            self.prev[b].append(a)

    def _walk(self, system, path):
        if not path:
            self.nodes, self.tag = set(), {}
        blocks = {b.name: b for b in system.blocks}
        wires = []

        def flat(line, src, sport):
            if line.dst_block:
                wires.append((src, sport, line.dst_block, line.dst_port))
            for br in line.branches:
                flat(br, src, sport)
        for ln in system.lines:
            if ln.src_block:
                flat(ln, ln.src_block, ln.src_port)
        ports = defaultdict(set)
        for s, sp, d, dp in wires:
            ports[s, "o"].add(sp)
            ports[d, "i"].add(dp)

        def lanes(name):
            b = blocks[name]
            if b.block_type == "Mux":
                return range(1, b.ports_in + 1)
            if b.tag in MATRIX:
                outs = [blocks[d].ports_out for s, _, d, _ in wires if s == name and blocks[d].block_type == "Demux"]
                return range(1, max(outs or [1]) + 1)
            return (0,)
        width = {}
        for s, sp, d, dp in wires:
            for k in lanes(s):
                self._edge((path + (s,), "o", sp, k), (path + (d,), "i", dp, k))
            width[d, dp] = lanes(s)
        for name, b in blocks.items():
            p = path + (name,)
            self.tag[p] = b.tag or b.block_type
            ins, outs = sorted(ports[name, "i"]), sorted(ports[name, "o"])
            base = "_".join(p)
            if b.tag in ("cdsEzCaRead", "cdsEzCaWrite"):
                base = name.split("-", 1)[-1]
            if b.tag in NAMED or b.tag in MATRIX:
                self.base[p] = base
            if b.block_type == "Mux":
                for i in ins:
                    self._edge((p, "i", i, 0), (p, "o", 1, i))
            elif b.block_type == "Demux":
                for o in outs:
                    self._edge((p, "i", 1, o), (p, "o", o, 0))
            elif b.tag in MATRIX:
                for r in lanes(name):
                    for c in width.get((name, 1), ()):
                        el = (p, "e", r, c)
                        self.label[el] = f"{base}_{r}_{c or 1}"
                        self._edge((p, "i", 1, c), el)
                        self._edge(el, (p, "o", 1, r))
            elif b.subsystem:
                self._walk(b.subsystem, p)
                for q in b.subsystem.blocks:
                    if q.block_type == "Inport":
                        self._edge((p, "i", q.port_num, 0), (p + (q.name,), "o", 1, 0))
                    if q.block_type == "Outport":
                        self._edge((p + (q.name,), "i", 1, 0), (p, "o", q.port_num, 0))
            elif b.block_type == "BusSelector":
                sig = [s.strip() for s in b.output_signals.split(",")]
                for o in outs:
                    self.label[p, "o", o, 0] = sig[o - 1].upper() if o <= len(sig) else f"ADC?{o}"
            elif b.block_type != "Reference" or "dac/" not in b.source_block:
                for o in outs or ([1] if b.tag in NAMED and b.tag != "cdsEzCaWrite" else []):
                    if b.tag in NAMED:
                        self.label[p, "o", o, 0] = base
                    for i in ins:
                        self._edge((p, "i", i, 0), (p, "o", o, 0))
            if "dac/" in b.source_block:
                for i in ins:
                    self.label[p, "i", i, 0] = f"DAC_0_{i - 1}"
            if b.tag == "cdsEzCaWrite":
                self.label[p, "i", 1, 0] = base
        self.nodes |= set(self.next) | set(self.prev)

    def find(self, name):
        name = re.sub(r"^Y1:[A-Z]+-", "", name).upper()
        for cut in (name, re.sub(r"_(IN1|IN2|INMON|OUT|OUT16|OUTPUT|GAIN|OFFSET|EXC|SWSTAT)(_DQ)?$", "", name)):
            hit = [n for n, v in self.label.items() if v.upper() == cut]
            if hit:
                return hit
            hit = [n for n, v in self.label.items() if n[1] == "e" and self.base[n[0]].upper() == cut]
            if hit:
                return hit
        raise SystemExit(f"{name}: no such block; blocks: {', '.join(sorted(set(self.base.values())))}")

    def step(self, starts, way, closed=()):
        """Nearest named nodes from starts, skipping closed labels."""
        table, seen, out, todo = (self.prev if way == "up" else self.next), set(starts), [], list(starts)
        while todo:
            for m in table[todo.pop(0)]:
                if m in seen:
                    continue
                seen.add(m)
                if m in self.label:
                    if self.label[m] not in closed and self.label[m] not in [self.label[x] for x in out]:
                        out.append(m)
                else:
                    todo.append(m)
        return out

    def tree(self, start, way, closed=()):
        """[(depth, label, repeated)] depth first."""
        done, rows = set(), []

        def rec(nodes, depth):
            for n in self.step(nodes, way, closed):
                lab = self.label[n]
                rows.append((depth, lab, lab in done))
                if lab not in done:
                    done.add(lab)
                    rec([x for x, v in self.label.items() if v == lab], depth + 1)
        done.add(self.label[start[0]])
        rec(start, 1)
        return rows


def load(model, mdl=None):
    path = mdl or os.path.join(MDL_DIR, model + ".mdl")
    with open(path, errors="replace") as f:
        return Graph(MdlParser(f.read()).parse(), f"Y1:{model[2:].upper()}-")


def connect():
    import nds2
    c = nds2.connection(*NDS)
    c.set_parameter("GAP_HANDLER", "STATIC_HANDLER_NAN")
    c.set_parameter("ITERATE_USE_GAP_HANDLERS", "false")
    return c


def online(conn):
    import nds2
    return {c.name: c.sample_rate for c in conn.find_channels("*", nds2.channel.CHANNEL_TYPE_ONLINE)}


def recorded(chans, g, label):
    """Recorded channels of one block: exact base, not those of a longer-named block."""
    pre = g.prefix + label
    longer = [g.prefix + v for v in list(g.base.values()) + list(g.label.values()) if v.startswith(label + "_")]
    return sorted(c for c in chans if (c == pre or c.startswith(pre + "_"))
                  and not any(c == x or c.startswith(x + "_") for x in longer))


def is_closed(gain, swstat):
    """SWSTAT bits: 10 input on, 12 output on."""
    if gain is not None and gain == 0:
        return True
    return swstat is not None and not (int(swstat) >> 10 & 1 and int(swstat) >> 12 & 1)


def closed_at(conn, chans, g, gps):
    """Labels that pass nothing at gps, and labels whose state could not be read."""
    import numpy as np

    def value(ch):
        if ch not in chans:
            return None
        for name, t in ((ch, gps), (ch + ".mean,s-trend", gps)):
            try:
                x = np.asarray(conn.fetch(int(t), int(t) + 1, [name])[0].data, float)
                if np.isfinite(x).any():
                    return float(x[np.isfinite(x)][0])
            except RuntimeError:
                pass
        return None
    shut, unknown = set(), set()
    for lab in {v for n, v in g.label.items() if g.tag[n[0]] in MATRIX or g.tag[n[0]] == "cdsFilt"}:
        gain = next((v for v in (value(g.prefix + lab + s) for s in ("_GAIN", "")) if v is not None), None)
        sw = value(g.prefix + lab + "_SWSTAT")
        if gain is None and sw is None:
            unknown.add(lab)
        elif is_closed(gain, sw):
            shut.add(lab)
    return shut, unknown


TEST = """Model {
  System {
    Name "t"
    Block { BlockType Reference Name "A" Tag "cdsFilt" Ports [1, 1] SourceBlock "cdsFilt/S" }
    Block { BlockType Reference Name "B" Tag "cdsOsc" Ports [1, 3] SourceBlock "cdsOsc/S" }
    Block { BlockType Mux Name "M" Ports [2, 1] Inputs "2" }
    Block { BlockType Reference Name "X" Tag "cdsFiltMuxMatrix" Ports [1, 1] SourceBlock "m/S" }
    Block { BlockType Demux Name "D" Ports [1, 2] }
    Block { BlockType Reference Name "P" Tag "cdsFilt" Ports [1, 1] SourceBlock "cdsFilt/S" }
    Block { BlockType Reference Name "Q" Tag "cdsFilt" Ports [1, 1] SourceBlock "cdsFilt/S" }
    Line { SrcBlock "A" SrcPort 1 DstBlock "M" DstPort 1 }
    Line { SrcBlock "B" SrcPort 1 DstBlock "M" DstPort 2 }
    Line { SrcBlock "M" SrcPort 1 DstBlock "X" DstPort 1 }
    Line { SrcBlock "X" SrcPort 1 DstBlock "D" DstPort 1 }
    Line { SrcBlock "D" SrcPort 1 DstBlock "P" DstPort 1 }
    Line { SrcBlock "D" SrcPort 2 DstBlock "Q" DstPort 1 }
  }
}
"""


def self_test():
    def up(text, name, closed=()):
        g = Graph(MdlParser(text).parse(), "Y1:T-")
        return [r[1] for r in g.tree(g.find(name), "up", closed)]
    text = re.sub(r"\{ (.*) \}", lambda m: "{\n" + re.sub(r" (?=(?:Name|Tag|Ports|SourceBlock|Inputs|SrcPort|DstBlock|DstPort) )", "\n", m[1]) + "\n}", TEST)
    assert up(text, "Q") == ["X_2_1", "A", "X_2_2", "B"], up(text, "Q")
    assert up(text, "P", {"X_1_1"}) == ["X_1_2", "B"], "a closed element must cut its path"
    cut = text.replace('SrcBlock "B"', 'SrcBlock "A"')
    assert cut != text and "B" not in up(cut, "Q"), "control: rewiring the model must change the answer"
    assert is_closed(0, None) and is_closed(1, 1 << 10) and not is_closed(1, 1 << 10 | 1 << 12)
    print("self-test passed (trace, closed element, rewired control, switch bits)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", choices=["up", "down", "show", "channels"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--model", default="y1dmd")
    ap.add_argument("--mdl", help="path of a .mdl file instead of the installed one")
    ap.add_argument("--gps", type=int)
    ap.add_argument("--nds", action="store_true")
    ap.add_argument("--dq", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not a.cmd or (a.cmd != "channels" and not a.name):
        ap.error("give a command and a block name")
    conn = connect() if a.cmd in ("channels", "show") or a.gps or a.nds else None
    chans = online(conn) if conn else {}
    if a.cmd == "channels":
        chans = {c: v for c, v in chans.items() if a.all or c.startswith(("Y1:DMD-", "Y1:AUX-"))}
        hit = [c for c in sorted(chans) if re.search(a.name or "", c) and (not a.dq or c.endswith("_DQ"))]
        for c in hit:
            print(f"{c} {chans[c]:g}")
        print(f"{len(hit)} of {len(chans)} recorded channels", file=sys.stderr)
        return None
    g = load(a.model, a.mdl)
    start = g.find(a.name)
    shut, unknown = closed_at(conn, chans, g, a.gps) if a.gps else (set(), set())
    if a.cmd == "show":
        for way in ("up", "down"):
            print(way + ":", ", ".join(g.label[n] for n in g.step(start, way, shut)) or "-")
        for lab in sorted({g.label[n] for n in start}):
            for c in recorded(chans, g, lab):
                print(f"  {c} {chans[c]:g}")
        return None
    print(", ".join(sorted({g.label[n] for n in start})))
    for depth, lab, again in g.tree(start, a.cmd, shut):
        extra = " (above)" if again else ""
        if lab in unknown:
            extra += " [state not recorded]"
        if a.nds and not again:
            extra += "  " + " ".join(c[len(g.prefix):] for c in recorded(chans, g, lab)
                                     if re.search(r"_DQ$|INMON$|OUT16$|OUTPUT$|GAIN$", c))
        print("  " * depth + lab + extra)
    return None


if __name__ == "__main__":
    main()
