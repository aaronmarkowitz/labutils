"""Print the overlay once from live EPICS (read-only; no OBS needed).

  ~/.conda/envs/obs-monitoring/bin/python -m obsmon.preview
"""
import os
import time

import epics

from . import adhoc, channels, reader


def main():
    r = reader.ChannelReader(epics)
    r.sweep_once()          # first sweep creates the PVs; channel access connects in the background
    time.sleep(2.0)
    r.sweep_once()
    s = r.snapshot()
    print(channels.format_overlay(s, time.time()))
    print("--- {} / {} channels connected; vacuum poller running: {}; another OBS recording: {}".format(
        sum(x.connected for x in s.readings.values()), len(s.readings), s.vac_poller_alive,
        adhoc.other_obs_recording(os.getpid())))


if __name__ == "__main__":
    main()
