# Open questions

Questions retain the numbering from the approved conversion plan. `PROVISIONAL`
values keep partial conversion runnable but must be confirmed before the output
is treated as final.

| Question | Status | Current behavior |
| --- | --- | --- |
| Q2 | Implemented, unconfirmed | Uses `Callithrix jacchus` as the binomial for “marmosets” |
| Q3 | Implemented, unconfirmed | Normalizes trial clocks with cumulative terminal event times |
| Q4 | Waiting on lab | Preserves numeric codes without guessed meanings; root sessions use `task-unknown` |
| Q6 | Waiting on lab | Uses `America/New_York`; camera manufacturer and positions remain unknown |
| Q8 | Waiting on requester | The lab-built `*_behavior_image.nwb` in `20261105_Mele_Mew` is reported as `UNCONVERTED` |
| Q9 | Implemented, unconfirmed | Numbers cameras by device serial, cameras 1-6 as on 20260623 and the overhead camera as 7 |

## Waiting on the lab

### Q4 — Behavioral codebook and task labels

The meanings of `behavior_events`, `task_type`, `rewarded`, and
`pull_or_release` are unknown. The TSV uses neutral record types and retains
each numeric value. The sidecar explicitly marks their meanings unresolved.
Provide a codebook and the task name for root-level sessions. The answer lands
in `code/config.yaml` and adds documented labels without altering raw values.

### Q6 — Acquisition hardware and timezone

Confirm the camera manufacturer, model, camera positions, and acquisition
timezone. The converter currently writes the serial number from each filename,
marks manufacturer unknown, and interprets acquisition times in
`America/New_York`. The answer lands in `code/config.yaml` and video sidecars.

Partial evidence from the lab's 20261105 NWB notes: cameras 1-6 are side
cameras and camera 7 (serial `M128567`) is overhead. Its session start time is
`2026-11-05T11:11:11-05:00`, consistent with `America/New_York`. Its session
description reads "spontaneous behaviour", a candidate task label for that
root-level session (Q4).

## Waiting on the requester

### Q8 — The lab-built NWB file

The 2026-12 upload put `sub-dyad1_ses-20261105T111111_behavior_image.nwb`
(2.3 GB) beside the session's videos. It was built by
`tools/yale_sessions/scripts/build_session_nwb.py` and holds:

- `CalibratedCamera` devices `cam1`-`cam7` with intrinsics, distortion, rotation and translation
- `ImageSeries` linking each raw AVI by file name, plus two downsampled previews
- `processing/behavior`: SAM mask tracks (`sam_tracks`, RLE masks per camera and frame), 3D centre of mass (`com3d`, 6 cameras, and `com3d_7cam`) with QC tables, and a `SubjectsTable`

The approved plan targets a BEP047 raw tree and has no place for derived
tracking. Choosing one is a strategy decision. Options include copying the file
unchanged into a BIDS `derivatives/` dataset, extracting the calibration into the
video sidecars, or leaving it in the incoming dandiset only. Its own identities
also differ from this conversion's. It names the dyad `dyad1` (here `cohort1`)
and the session `20261105T111111` (here `ses-20261105`). Its animal identities
are `obj0` and `obj1`, provisional until lever 1 is read in the video. Its notes
say experimenter, institution and lab ("Saxena lab") need confirmation before
any deposit. The converter reports it as `UNCONVERTED` and writes nothing from it.

## Implemented as proposed but unconfirmed

### Q9 — Camera numbering by serial

The 2026-12 upload names its videos `Take_<date>_<time>-Camera_<N>_<serial>.avi`,
and its `N` no longer matches the camera. Two files are `Camera_5` (serials
`M122963` and `M122856`), and the new overhead camera is `Camera_4`. Using the
filename number would write two videos to `recording-camera5`. The converter
now takes `N` from `cameras.serial_numbers` in `code/config.yaml`. Cameras 1-6
keep the numbers their serials had in the 20260623 filenames, which also match
the `cam1`-`cam6` numbering inside the lab's NWB, and the overhead camera is 7.
Earlier outputs keep their names. A serial missing from the map falls back to
its filename number, and two videos on one label fail the session. Confirm the
numbering, or supply the lab's own camera names.


### Q2 — Exact marmoset species

The common name “marmosets” is provisionally represented as *Callithrix
jacchus*. Confirm the exact Latin binomial. It is marked `PROVISIONAL Q2` in
`code/config.yaml`, `participants.json`, and normalized subject metadata.

### Q3 — Timestamp normalization

Trial-relative behavioral and lever timestamps are offset by cumulative
terminal behavior-event times; first-trial offset is zero, trial-record times
and manual rewards are session-relative. Original times and their reference are
retained in every row. Correct this interpretation if a later clock audit
finds a different relationship.

## Resolved

| Question | Decision | Source |
| --- | --- | --- |
| Q1 | Support sessions with video, events, or both and enrich them later | Request 2 |
| Q5 | Use `sub-cohort<id>` and link comma-separated individual IDs | Request 2 |
| Q6 (people) | Steve Chang; Taylor Wise and Jeffrey Walker; Taylor Wise contact; no prior code | Request 2 |
| Q7 | GitHub and Ubuntu package access supplied | Request 2 |
