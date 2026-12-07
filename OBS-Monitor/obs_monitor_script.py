"""OBS 26 script for the monitor OBS instance (load it only in the Monitor scene collection).

* Overlay: polls the vacuum, trap-laser and UV-laser EPICS channels read-only on a
  background thread (obsmon.reader) and writes them into the text source
  "Status overlay" once a second.
* Recording: obsmon.controller keeps recording in `chunk_minutes` chunks. Before each start it
  either deletes the oldest chunks (obsmon.prune; "Archive old chunks" off) or, with it on,
  starts a detached obsmon.archive run when the cap or the free-space margin is reached, which
  compresses the closed chunks into one dated archive folder. Recording stops if the free-space
  floor cannot be met; it can yield while another OBS instance is recording (obsmon.adhoc).

OBS 26 runs scripts in the system libpython3.9; this file puts the obs-monitoring
conda env's site-packages (pyepics) and this directory on sys.path first.
Override the env location with the OBSMON_SITE environment variable.
"""
import os
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_SITE = os.environ.get("OBSMON_SITE",
                       os.path.expanduser("~/.conda/envs/obs-monitoring/lib/python3.9/site-packages"))
for _p in (_SITE, _HERE):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import obspython as obs  # noqa: E402
from obsmon import adhoc, archive, channels, controller, prune  # noqa: E402

# A stop request file makes the script stop recording, so `stop_monitor_obs.sh` can then close OBS
# without OBS 26's unconditional "Exit OBS? ... recordings will be shut down" prompt (it has no
# setting to disable it). While the file exists the controller stays PAUSED (auto-resume held off).
# Delete-oldest trims archives back to just above the floor, not floor + margin: projected for CRF 38
# (review/2026-12-07-disk-timeline.py) this holds 90-97 days of history (about 5 days per trim) instead of
# a 54-96 day sawtooth that drops about 41 days at once.
TRIM_ABOVE_FLOOR_GB = 0.5
STOP_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config/obs-monitor")),
                         "obsmon-stop")

_state = {"reader": None, "ctl": None, "loaded_at": None, "frontend_ready": False,
          "settings": {}, "last_text": None, "warned_source": False, "last_refresh": 0.0}

# Window captures (xcomposite_input) to re-read. Under this display's software OpenGL (llvmpipe)
# OBS 26's window capture keeps a one-time copy of the window and refreshes it only when its
# settings are re-applied (a focus change or resize does that implicitly). Re-applying the
# unchanged settings every `refresh_window_s` keeps the copy current. (Window off-screen images
# were verified live with xwd on 2026-12-04; the OBS-side mechanism is inferred.)
WINDOW_SOURCES = ("Camera", "Pump")


def _log(msg):
    print(time.strftime("%H:%M:%S ") + msg)


class _Api:
    """The controller's view of OBS. Only start/stop recording are frontend calls."""

    def recording_active(self):
        return obs.obs_frontend_recording_active()

    def start_recording(self):
        obs.obs_frontend_recording_start()

    def stop_recording(self):
        obs.obs_frontend_recording_stop()

    def adhoc_active(self):
        return adhoc.other_obs_recording(
            os.getpid(), own_record_dir=os.path.expanduser(_state["settings"].get("record_dir", "")))

    def log(self, msg):
        _log(msg)

    def prune(self):
        s = _state["settings"]
        d = os.path.expanduser(s["record_dir"])
        if s.get("archive_old"):
            return self._archive(s, d)
        try:
            plan = prune.prune(d, s["cap_gb"], s["floor_gb"], log=_log)
            return plan.floor_met
        except prune.PruneRefused as e:
            _log("[obsmon] prune refused ({}); checking free space only".format(e))
            probe = d if os.path.isdir(d) else os.path.expanduser("~")
            return shutil.disk_usage(probe).free >= s["floor_gb"] * prune.GB
        except Exception as e:  # never let a pruning bug kill the timer
            _log("[obsmon] prune error {!r}".format(e))
            return True

    def _archive(self, s, d):
        """Archive mode: starts obsmon.archive detached when due. Live chunks are never deleted here;
        with archive_full_policy "delete-oldest" and free space below the floor, whole old archive
        folders are trimmed first, so the boundary still records."""
        probe = d if os.path.isdir(d) else os.path.expanduser("~")
        try:
            if (s.get("archive_full_policy") == "delete-oldest"
                    and shutil.disk_usage(probe).free < s["floor_gb"] * prune.GB):
                # trim first, so this boundary still records; never touches the newest/unfinished archive
                archive.trim_archives(d, (s["floor_gb"] + TRIM_ABOVE_FLOOR_GB) * prune.GB, log=_log)
            why = archive.should_archive(d, s["cap_gb"] * prune.GB, s["floor_gb"] * prune.GB,
                                         s["archive_margin_gb"] * prune.GB)
            pending = archive.unfinished_archive(d)
            busy = archive.running_pid(d)
            if busy:
                _log("[obsmon] archive run {} still going".format(busy))
            elif why or pending:
                log_path = os.path.join(os.path.dirname(STOP_FILE), "archive.log")
                pid = archive.launch_detached(d, s["cap_gb"], s["floor_gb"], s["archive_margin_gb"], log_path,
                                              crf=s.get("archive_crf"))
                _log("[obsmon] archive started (pid {}): {}".format(pid, why or "resuming " + pending))
        except Exception as e:  # never let an archive bug kill the timer
            _log("[obsmon] archive error {!r}".format(e))
        return shutil.disk_usage(probe).free >= s["floor_gb"] * prune.GB


# ------------------------------------------------------------------ OBS script API
def script_description():
    return ("MAST-QG monitor: EPICS status overlay (vacuum, trap lasers + intensity servos, UV laser), "
            "chunked low-rate recording with pruning; optionally stops while another OBS records.")


def script_defaults(settings):
    obs.obs_data_set_default_bool(settings, "enabled", True)
    obs.obs_data_set_default_int(settings, "chunk_minutes", 120)
    obs.obs_data_set_default_int(settings, "auto_resume_minutes", 10)
    obs.obs_data_set_default_bool(settings, "yield_to_adhoc", False)   # Alma 2026-12-04: record through ad hoc clips
    obs.obs_data_set_default_string(settings, "record_dir", "~/Videos/monitor")
    obs.obs_data_set_default_int(settings, "cap_gb", 20)
    obs.obs_data_set_default_int(settings, "floor_gb", 15)
    obs.obs_data_set_default_bool(settings, "archive_old", False)  # on after Alma approves the quality sample
    obs.obs_data_set_default_int(settings, "archive_margin_gb", 5)
    # "delete-oldest": oldest archive folders go below the floor; "stop": recording stops there instead
    obs.obs_data_set_default_string(settings, "archive_full_policy", "delete-oldest")  # Alma 2026-12-07
    obs.obs_data_set_default_int(settings, "archive_crf", 30)   # quality: higher = smaller; Alma asked for harder
    obs.obs_data_set_default_string(settings, "text_source", "Status overlay")
    obs.obs_data_set_default_int(settings, "refresh_window_s", 1)


def script_properties():
    p = obs.obs_properties_create()
    obs.obs_properties_add_bool(p, "enabled", "Monitor enabled")
    obs.obs_properties_add_int(p, "chunk_minutes", "Chunk length (min)", 1, 240, 1)
    obs.obs_properties_add_int(p, "auto_resume_minutes", "Auto-resume after manual stop (min, 0 = never)", 0, 1440, 1)
    obs.obs_properties_add_bool(p, "yield_to_adhoc", "Stop while another OBS is recording")
    obs.obs_properties_add_text(p, "record_dir", "Recording folder (must match the profile)", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_int(p, "cap_gb", "Keep at most (GB)", 1, 400, 1)
    obs.obs_properties_add_int(p, "floor_gb", "Keep free on disk (GB)", 1, 400, 1)
    obs.obs_properties_add_bool(p, "archive_old", "Archive old chunks (compress) instead of deleting them")
    obs.obs_properties_add_int(p, "archive_margin_gb", "Archive when free space < floor + (GB)", 0, 100, 1)
    obs.obs_properties_add_int(p, "archive_crf", "Archive compression (x264 CRF, higher = smaller)", 18, 51, 1)
    obs.obs_properties_add_text(p, "archive_full_policy", "When archives fill the disk: stop | delete-oldest",
                                obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(p, "text_source", "Overlay text source", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_int(p, "refresh_window_s", "Re-read window captures every (s, 0 = off)", 0, 60, 1)
    obs.obs_properties_add_button(p, "pause", "Pause monitor", _on_pause)
    obs.obs_properties_add_button(p, "resume", "Resume monitor now", _on_resume)
    return p


def script_update(settings):
    s = {
        "enabled": obs.obs_data_get_bool(settings, "enabled"),
        "chunk_minutes": obs.obs_data_get_int(settings, "chunk_minutes"),
        "auto_resume_minutes": obs.obs_data_get_int(settings, "auto_resume_minutes"),
        "yield_to_adhoc": obs.obs_data_get_bool(settings, "yield_to_adhoc"),
        "record_dir": obs.obs_data_get_string(settings, "record_dir"),
        "cap_gb": obs.obs_data_get_int(settings, "cap_gb"),
        "floor_gb": obs.obs_data_get_int(settings, "floor_gb"),
        "archive_old": obs.obs_data_get_bool(settings, "archive_old"),
        "archive_margin_gb": obs.obs_data_get_int(settings, "archive_margin_gb"),
        "archive_full_policy": obs.obs_data_get_string(settings, "archive_full_policy"),
        "archive_crf": obs.obs_data_get_int(settings, "archive_crf"),
        "text_source": obs.obs_data_get_string(settings, "text_source"),
        "refresh_window_s": obs.obs_data_get_int(settings, "refresh_window_s"),
    }
    _state["settings"] = s
    ctl = _state["ctl"]
    if ctl is not None:
        ctl.cfg.chunk_s = 60.0 * s["chunk_minutes"]
        ctl.cfg.auto_resume_s = 60.0 * s["auto_resume_minutes"]
        ctl.cfg.yield_to_adhoc = s["yield_to_adhoc"]
        if _state["frontend_ready"]:
            ctl.set_enabled(s["enabled"], time.time())
        else:
            ctl.enabled = s["enabled"]


def script_load(settings):
    script_update(settings)
    s = _state["settings"]
    cfg = controller.Config(chunk_s=60.0 * s["chunk_minutes"], auto_resume_s=60.0 * s["auto_resume_minutes"],
                            yield_to_adhoc=s["yield_to_adhoc"])
    _state["ctl"] = controller.Controller(_Api(), cfg, enabled=s["enabled"])
    _state["loaded_at"] = time.time()
    _log("[obsmon] old chunks: {} (crf {}, disk-full policy {}, cap {} GB, floor {} GB, margin {} GB)".format(
        "ARCHIVE" if s["archive_old"] else "DELETE oldest", s["archive_crf"], s["archive_full_policy"],
        s["cap_gb"], s["floor_gb"], s["archive_margin_gb"]))
    if os.path.exists(STOP_FILE):           # stale request from a stop that never completed
        try:
            os.remove(STOP_FILE)
        except OSError:
            pass
    try:
        import epics
        from obsmon import reader
        r = reader.ChannelReader(epics)
        r.start()
        _state["reader"] = r
        _log("[obsmon] EPICS reader started (pyepics {} from {})".format(epics.__version__, epics.__file__))
    except Exception as e:
        _log("[obsmon] EPICS reader NOT started: {!r}".format(e))
    obs.obs_frontend_add_event_callback(_on_event)
    obs.timer_add(_tick, 1000)


def script_unload():
    obs.timer_remove(_tick)
    r = _state["reader"]
    if r is not None:
        r.stop(timeout=5.0)
        _state["reader"] = None


# ------------------------------------------------------------------ callbacks
def _on_event(event):
    ctl, now = _state["ctl"], time.time()
    if ctl is None:
        return
    if event == obs.OBS_FRONTEND_EVENT_FINISHED_LOADING:
        _state["frontend_ready"] = True
        ctl.on_loaded(now)
    elif event == obs.OBS_FRONTEND_EVENT_RECORDING_STARTED:
        ctl.on_recording_started(now)
    elif event == obs.OBS_FRONTEND_EVENT_RECORDING_STOPPED:
        ctl.on_recording_stopped(now)
    elif event == obs.OBS_FRONTEND_EVENT_EXIT:
        script_unload()


def _on_pause(props, prop):
    if _state["ctl"] is not None:
        _state["ctl"].request_pause(time.time())
    return False


def _on_resume(props, prop):
    if _state["ctl"] is not None:
        _state["ctl"].request_resume(time.time())
    return False


def _tick():
    now = time.time()
    ctl = _state["ctl"]
    # Script added to an already-running OBS: FINISHED_LOADING never fires, so start after 5 s.
    if ctl is not None and not _state["frontend_ready"] and now - _state["loaded_at"] > 5.0:
        _state["frontend_ready"] = True
        ctl.on_loaded(now)
    if ctl is not None and _state["frontend_ready"] and os.path.exists(STOP_FILE):
        if ctl.state != controller.PAUSED:
            _log("[obsmon] stop requested ({}): stopping recording".format(STOP_FILE))
            ctl.request_pause(now)
        ctl.paused_at = now                 # hold auto-resume while the request stands
    if ctl is not None and _state["frontend_ready"]:
        try:
            ctl.tick(now)
        except Exception as e:
            _log("[obsmon] controller error {!r}".format(e))
    _refresh_window_captures(now)
    _update_overlay(now)


def _refresh_window_captures(now):
    period = _state["settings"].get("refresh_window_s", 0)
    if not period or now - _state["last_refresh"] < period:
        return
    _state["last_refresh"] = now
    for name in WINDOW_SOURCES:
        src = obs.obs_get_source_by_name(name)
        if src is None:
            continue
        if obs.obs_source_get_id(src) == "xcomposite_input":
            data = obs.obs_source_get_settings(src)
            obs.obs_source_update(src, data)
            obs.obs_data_release(data)
        obs.obs_source_release(src)


def _update_overlay(now):
    r = _state["reader"]
    if r is None:
        text = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now)) + "\nEPICS reader not running (see script log)"
    else:
        text = channels.format_overlay(r.snapshot(), now)
    if text == _state["last_text"]:
        return
    src = obs.obs_get_source_by_name(_state["settings"].get("text_source", "Status overlay"))
    if src is None:
        if not _state["warned_source"]:
            _log("[obsmon] text source '{}' not found".format(_state["settings"].get("text_source")))
            _state["warned_source"] = True
        return
    data = obs.obs_data_create()
    obs.obs_data_set_string(data, "text", text)
    obs.obs_source_update(src, data)
    obs.obs_data_release(data)
    obs.obs_source_release(src)
    _state["last_text"] = text
