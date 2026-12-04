"""OBS-Monitor: low-data continuous OBS recording of the MAST-QG experiment.

Modules
-------
channels   : EPICS channel list and pure overlay formatting (no EPICS, no OBS imports).
reader     : background thread that polls the channels read-only with pyepics.
controller : pure state machine for chunked recording, ad hoc pause and auto-resume.
prune      : size-cap / free-space-floor pruner for the monitor's own recordings.
"""
