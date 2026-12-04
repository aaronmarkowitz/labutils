# Review log (labutils)

## 2026-12-04 — OBS-Monitor handback (page reviewed at 7a2f0aa)
Page: https://claude.ai/artifact/HNkDBLaNCrsNUr4HwWx3rM · answers submitted 2026-12-04T21:26Z
- Trial go-ahead: **run it now**.
- Monitor during ad hoc clips: **record straight through** (no pause). Implemented as the script
  default `yield_to_adhoc = False`; the stop-while-another-OBS-records option stays as a setting.
- "Laser state": **keep the X/Z powers and also show whether each intensity servo is engaged**.
  Rule (from the engage/disengage scripts) implemented in `obsmon/channels.py::servo_state`;
  to be shown for approval on the next review page.
