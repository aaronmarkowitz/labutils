"""Disk timeline for the monitor folder, 2-h steps, following obs_monitor_script._Api._archive's order:
(1) delete-oldest: if free < floor, trim whole oldest archive folders (never the newest) until free >= trim target;
(2) archive if live >= cap, or free < floor (any closed), or free < floor+margin with >= MIN_BATCH closed;
(3) the boundary records if free >= floor, else it is lost (counted).
Inputs measured 2026-12-07 11:20: free 23.05 GB, live 6.90 GB, live rate 3.1 GB/day. 1 GB = 1e9 B.
Assumes nothing else on the disk changes.
Usage: python3 2026-12-07-disk-timeline.py <archive MB per 2-h chunk> [trim margin GB above floor] [days]"""
import sys

FREE0, LIVE0, RATE = 23.05, 6.90, 3.1
FLOOR, MARGIN, CAP, MIN_BATCH = 15.0, 5.0, 20.0, 3.0
STEP = RATE / 12
MB = float(sys.argv[1]) if len(sys.argv) > 1 else 74.0
RATIO = MB / 256.4
TRIM_MARGIN = float(sys.argv[2]) if len(sys.argv) > 2 else MARGIN
DAYS = float(sys.argv[3]) if len(sys.argv) > 3 else 400

free, live, archives, t = FREE0, LIVE0, [], 0.0      # archives: list of [GB, hours of recording]
first_trim, lost, trims, kept_after = None, 0, [], []
live_h = LIVE0 / RATE * 24
while t < DAYS:
    t += 2 / 24
    if free >= FLOOR:                                 # this boundary records a chunk
        free -= STEP; live += STEP; live_h += 2
    else:
        lost += 1
    closed, closed_h = live - STEP, live_h - 2
    if free < FLOOR:
        removed = 0.0
        while free < FLOOR + TRIM_MARGIN and len(archives) > 1:
            gb, h = archives.pop(0); free += gb; removed += h
        if removed:
            trims.append(removed / 24)
            first_trim = first_trim or t
    if (live >= CAP and closed > 0) or (free < FLOOR and closed > 0) or \
            (free < FLOOR + MARGIN and closed >= MIN_BATCH):
        archives.append([closed * RATIO, closed_h])
        free += closed * (1 - RATIO); live -= closed; live_h -= closed_h
    if first_trim:
        kept_after.append((live_h + sum(h for _, h in archives)) / 24)

print("{:.1f} MB/2h, trim to floor+{:.1f} GB: first trim day {}, history after it {:.0f}-{:.0f} days, "
      "per trim {:.0f}-{:.0f} days removed, {} trims, boundaries lost {}".format(
          MB, TRIM_MARGIN, "{:.1f}".format(first_trim) if first_trim else "none",
          min(kept_after) if kept_after else 0, max(kept_after) if kept_after else 0,
          min(trims) if trims else 0, max(trims) if trims else 0, len(trims), lost))
