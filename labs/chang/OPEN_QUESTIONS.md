# Open questions

Questions retain the numbering from the approved conversion plan. `PROVISIONAL`
values keep partial conversion runnable but must be confirmed before the output
is treated as final.

| Question | Status | Current behavior |
| --- | --- | --- |
| Q2 | Implemented, unconfirmed | Uses `Callithrix jacchus` as the binomial for “marmosets” |
| Q3 | Implemented, unconfirmed | Normalizes trial clocks with cumulative terminal event times |
| Q4 | Waiting on lab | Preserves numeric codes without guessed meanings; root sessions use `task-unknown` |
| Q6 | Waiting on lab | Uses `America/New_York`; OptiTrack PrimeX 13 for cameras 1-6 from the lab's NWB; the overhead model and positions remain unknown |
| Q9 | Implemented, unconfirmed | Numbers cameras by device serial, cameras 1-6 as on 20260623 and the overhead camera as 7 |
| Q10 | Waiting on lab | The standardized lab NWB says `Chang lab` and keeps the provisional `obj0`/`obj1` identities |

## Waiting on the lab

### Q4 — Behavioral codebook and task labels

The meanings of `behavior_events`, `task_type`, `rewarded`, and
`pull_or_release` are unknown. The TSV uses neutral record types and retains
each numeric value. The sidecar explicitly marks their meanings unresolved.
Provide a codebook and the task name for root-level sessions. The answer lands
in `code/config.yaml` and adds documented labels without altering raw values.

### Q6 — Acquisition hardware and timezone

Confirm the camera manufacturer, model, camera positions, and acquisition
timezone. The converter writes the serial number from each filename and
interprets acquisition times in `America/New_York`. The answer lands in
`code/config.yaml`, the video sidecars and the standardized NWB devices.

The lab's 20261105 NWB supplies partial answers, now used provisionally. Its
device descriptions name cameras 1-6 "OptiTrack PrimeX 13", so
`cameras.manufacturer` and `cameras.models` carry that. Video sidecars say
`DeviceManufacturer` and `ManufacturersModelName` with a `PROVISIONAL Q6`
prefix, and the NWB links each camera to a `DeviceModel`. Camera 7 (serial
`M128567`) is overhead and only called "OptiTrack camera", so its model stays
unset. The session start time is `2026-11-05T11:11:11-05:00`, consistent with
`America/New_York`. Its session description reads "spontaneous behaviour", a
candidate task label for that root-level session (Q4).

### Q10 — Metadata in the lab-built NWB

The lab's NWB asks for confirmation before any deposit of its experimenter,
institution and lab. The standardized copy now says lab `Chang lab` (was
`Saxena lab`), institution `Yale University`, and experimenters Taylor Wise and
Jeffrey Walker, from Request 2. The NWB's notes suggest the tracking itself was
built with the Saxena lab's tools, which the derivative's
`dataset_description.json` credits. Confirm the lab, and whether Saxena lab
members belong among the derivative's authors.

The lab's `SubjectsTable` names its animals `obj0` and `obj1`, provisional
until lever 1 is read in the video. Nothing in the upload ties them to Mele or
Mew, so they stay unmapped. The NWB subject is the cohort `cohort1`. When the
lab supplies the mapping, it lands in `code/config.yaml` and the converter can
add the names without changing the `obj` ids.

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
| Q8 | The lab-built NWB is copied whole into `derivatives/pipeline-samcom/`, a BIDS derivative of a study-level dandiset root, with DANDI metadata filled in and video links pointed at `sourcedata/rawbids` | Request 4, see below |

### Q8 — Where the lab-built NWB went

Request 4 asked for the NWB to be merged with whatever it lacked and made
valid for upload. Placement was not specified, so the converter follows the
repository's standard for processed files beside a BEP047 tree (Talmo
precedent). The dandiset root becomes a `DatasetType: "study"` dataset, and
the NWB goes into the derivative `derivatives/pipeline-samcom/` as
`sub-cohort1/ses-20261105/sub-cohort1_ses-20261105_behavior+image.nwb`. That
name is what `dandi organize` would give the file, and it uses the BIDS tree's
subject and session labels. A study root also keeps DANDI from validating
`sourcedata/rawbids` against the released BIDS schema, which rejects every
BEP047 file. Without it, upload gating refused those files.

The file keeps every group the lab wrote. `code/README.md` lists each field the
converter changes. The sidecar and the file's notes record the original values.
No ecephys exists in this session, the NWB, or Dandiset `000517`, so BEP032
does not apply.

Alternatives, if the requester prefers one:

- An NWB at the dandiset root, `sub-cohort1/sub-cohort1_ses-20261105_behavior+image.nwb`, in DANDI's own layout. This needs no study root, but then `sourcedata/rawbids` is validated as its own BIDS dataset again.
- Extracting the calibration into the BEP047 video sidecars and leaving the tracking in the incoming dandiset only.
- One NWB per animal, once `obj0`/`obj1` are mapped to Mele and Mew (Q10).
