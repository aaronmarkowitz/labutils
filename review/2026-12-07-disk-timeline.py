"""Disk timeline for the monitor folder under three settings, in 2-h steps (1 GB = 1e9 B).
Inputs measured 2026-12-07 11:20: free 23.05 GB (obsmon.prune --dry-run), live chunks 6.90 GB,
live rate 3.1 GB/day (256-265 MB per 2-h chunk), archive ratio 74.0/256.4 = 0.289 (CRF 30, audio dropped).
Assumes nothing else on the disk grows or shrinks."""
FREE0, LIVE0, RATE, RATIO = 23.05, 6.90, 3.1, 74.0 / 256.4
FLOOR, MARGIN, CAP, MIN_BATCH = 15.0, 5.0, 20.0, 3.0
STEP = RATE / 12


def sim(mode, days=60):
    free, live, archives, t, events = FREE0, LIVE0, [], 0.0, []
    while t < days:
        t += 2 / 24
        free -= STEP
        live += STEP
        closed = live - STEP                         # the newest chunk is still being written
        if mode == "delete-chunks":                  # today's pruner: oldest live chunks go at cap/floor
            while (live > CAP or free < FLOOR) and closed > 0:
                d = min(STEP, closed)
                live -= d; closed -= d; free += d
                if not events:
                    events.append(("pruner starts deleting oldest chunks", t))
            continue
        due = (live >= CAP and closed > 0) or (free < FLOOR and closed > 0) or \
              (free < FLOOR + MARGIN and closed >= MIN_BATCH)
        if due:
            archives.append(closed * RATIO)
            free += closed * (1 - RATIO); live -= closed
            if len(archives) == 1:
                events.append(("first archive run", t))
        if free < FLOOR:
            if mode == "archive+stop":
                events.append(("recording stops at the floor", t)); break
            while free < FLOOR + MARGIN and len(archives) > 1:
                free += archives.pop(0)
                if not any(e[0].startswith("oldest archive") for e in events):
                    events.append(("oldest archive deleted first time", t))
    kept_days = (live + sum(archives) / RATIO) / RATE
    return events, len(archives), kept_days, free


import sys
if len(sys.argv) > 1:                                # archive size in MB per 2-h chunk, e.g. 25.1 for CRF 34
    RATIO = float(sys.argv[1]) / 256.4
for mode in ("delete-chunks", "archive+stop", "archive+delete-oldest"):
    ev, n, kept, free = sim(mode, days=float(sys.argv[2]) if len(sys.argv) > 2 else 60)
    print("{:22s}".format(mode), "; ".join("{} at day {:.1f}".format(e, t) for e, t in ev),
          "| archives {} | recordings kept {:.1f} days | free {:.1f} GB".format(n, kept, free))
