"""Delete the oldest monitor recordings to respect a size cap and a free-space floor.

Scope guard (this is the only code in the project that deletes anything):
  * the directory must contain the marker file `.obs-monitor-dir` (written by install.py);
  * only regular files named  monitor_YYYY-MM-DD_hh-mm-ss.mkv  are considered;
  * the newest matching file and any file modified in the last `min_age_s` seconds are
    never deleted (the chunk OBS is writing).
Sizes are decimal: 1 GB = 1e9 bytes.

CLI (obs-monitoring env):
  python -m obsmon.prune --dir ~/Videos/monitor --cap-gb 20 --floor-gb 15 --dry-run
  python -m obsmon.prune --self-test      # planted-truth check in a temp dir, deletes nothing real
"""
import argparse
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, List

MARKER = ".obs-monitor-dir"
NAME_RE = re.compile(r"^monitor_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.mkv$")
GB = 1e9


class PruneRefused(RuntimeError):
    pass


@dataclass
class Plan:
    directory: str
    delete: List[str] = field(default_factory=list)
    total_before: int = 0
    total_after: int = 0
    free_before: int = 0
    free_after: int = 0
    floor_met: bool = True
    cap_met: bool = True


def plan_prune(directory: str, cap_bytes: float, floor_bytes: float, now: float = None,
               min_age_s: float = 120.0,
               disk_free: Callable[[str], int] = lambda d: shutil.disk_usage(d).free) -> Plan:
    now = time.time() if now is None else now
    if os.path.islink(directory) or not os.path.isdir(directory):
        raise PruneRefused("not a real directory: {}".format(directory))
    if not os.path.isfile(os.path.join(directory, MARKER)):
        raise PruneRefused("marker {} missing in {}; refusing to delete anything".format(MARKER, directory))
    files = []
    for name in os.listdir(directory):
        p = os.path.join(directory, name)
        if NAME_RE.match(name) and os.path.isfile(p) and not os.path.islink(p):
            st = os.stat(p)
            files.append((st.st_mtime, name, st.st_size))
    files.sort()
    total = sum(f[2] for f in files)
    free = disk_free(directory)
    plan = Plan(directory=directory, total_before=total, free_before=free)
    protected = {files[-1][1]} if files else set()
    protected |= {n for (m, n, s) in files if now - m < min_age_s}
    for mtime, name, size in files:
        if total <= cap_bytes and free >= floor_bytes:
            break
        if name in protected:
            continue
        plan.delete.append(name)
        total -= size
        free += size
    plan.total_after, plan.free_after = total, free
    plan.cap_met = total <= cap_bytes
    plan.floor_met = free >= floor_bytes
    return plan


def execute(plan: Plan, log: Callable[[str], None] = print) -> None:
    for name in plan.delete:
        if not NAME_RE.match(name):   # belt and braces: plan objects can be hand-built
            raise PruneRefused("refusing non-monitor file {}".format(name))
        os.unlink(os.path.join(plan.directory, name))
        log("[obsmon.prune] deleted {}".format(name))


def prune(directory, cap_gb, floor_gb, dry_run=False, log=print, **kw) -> Plan:
    plan = plan_prune(directory, cap_gb * GB, floor_gb * GB, **kw)
    log("[obsmon.prune] {}: total {:.2f} GB, free {:.2f} GB; delete {} file(s){}; floor {}".format(
        directory, plan.total_before / GB, plan.free_before / GB, len(plan.delete),
        " (dry run)" if dry_run else "", "met" if plan.floor_met else "NOT MET"))
    if not dry_run:
        execute(plan, log)
    return plan


def self_test() -> int:
    """Planted truth: 5 chunks of 1 MB, cap 2.5 MB, newest 'being written' -> oldest 3 go.
    Controls: no marker -> refusal; a non-matching file is never selected."""
    ok = True
    with tempfile.TemporaryDirectory() as d:
        now = 1_000_000.0
        names = ["monitor_2026-12-0{}_00-00-00.mkv".format(i) for i in range(1, 6)]
        for i, n in enumerate(names):
            p = os.path.join(d, n)
            with open(p, "wb") as f:
                f.write(b"\0" * 1_000_000)
            os.utime(p, (now - 3600 * (5 - i), now - 3600 * (5 - i)))
        with open(os.path.join(d, "keep_me.mkv"), "wb") as f:
            f.write(b"\0" * 5_000_000)
        try:
            plan_prune(d, 2.5e6, 0, now=now, disk_free=lambda _: 10**12)
            print("FAIL control: pruned a directory without the marker"); ok = False
        except PruneRefused:
            print("ok   control: no marker -> refused")
        open(os.path.join(d, MARKER), "w").close()
        plan = plan_prune(d, 2.5e6, 0, now=now, disk_free=lambda _: 10**12)
        want = names[:3]
        print(("ok  " if plan.delete == want else "FAIL") + " planted: delete {} (want {})".format(plan.delete, want))
        ok &= plan.delete == want and "keep_me.mkv" not in plan.delete
        execute(plan, log=lambda s: None)
        left = sorted(os.listdir(d))
        ok &= left == sorted([MARKER, "keep_me.mkv"] + names[3:])
        print(("ok  " if ok else "FAIL") + " after execute: {}".format(left))
    print("SELF-TEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=os.path.expanduser("~/Videos/monitor"))
    ap.add_argument("--cap-gb", type=float, default=20.0)
    ap.add_argument("--floor-gb", type=float, default=15.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    try:
        plan = prune(a.dir, a.cap_gb, a.floor_gb, dry_run=a.dry_run)
    except PruneRefused as e:
        print("[obsmon.prune] REFUSED:", e)
        return 2
    for n in plan.delete:
        print(("would delete " if a.dry_run else "deleted ") + n)
    return 0 if plan.floor_met else 3


if __name__ == "__main__":
    sys.exit(main())
