# Review log (labutils)

## 2026-12-04 — OBS-Monitor handback (page reviewed at 7a2f0aa)
Page: https://claude.ai/artifact/HNkDBLaNCrsNUr4HwWx3rM · answers submitted 2026-12-04T21:26Z
- Trial go-ahead: **run it now**.
- Monitor during ad hoc clips: **record straight through** (no pause). Implemented as the script
  default `yield_to_adhoc = False`; the stop-while-another-OBS-records option stays as a setting.
- "Laser state": **keep the X/Z powers and also show whether each intensity servo is engaged**.
  Rule (from the engage/disengage scripts) implemented in `obsmon/channels.py::servo_state`;
  to be shown for approval on the next review page.

## 2026-12-07 — OBS-Monitor archiver (page reviewed at 71f8c93)
Page: https://claude.ai/artifact/8btSsBdh9sUPmijmaqARVY · answers submitted 2026-12-07T16:38Z
- Archive quality (CRF 30 sample, 256 → 74 MB per 2-h chunk): **compress harder**. Next: samples at
  stronger settings on the next page; archiver stays off until a setting is chosen.
- Disk-full policy: **delete the oldest archive folder** (whole folders, oldest first, never the newest,
  only below the 15 GB floor). Implemented as `archive_full_policy = "delete-oldest"`; the trim-first
  fix that makes it keep recording at that boundary is 418371c (after the reviewed sha).

## 2026-12-07 — OBS-Monitor archive compression (page reviewed at f31bdd1)
Page: https://claude.ai/artifact/HUh32ewyoSgHx18HYg8Cu4 (v2) · answers submitted 2026-12-07T17:29Z
- Compression level: **CRF 42** (6.7–7.4 MB per 2-h recording; projected 123–145 days of history with
  delete-oldest). Alma in chat: "start archiving". Applied as code defaults archive_old = True,
  archive_crf = 42, archive.ENCODE crf = 42 (so a manual run without --crf also uses 42).
