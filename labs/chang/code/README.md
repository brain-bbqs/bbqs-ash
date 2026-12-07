# Chang conversion code

`convert_raw_to_bids.py` converts the Chang lab's dyadic recordings into a
BIDS `beh` tree following BEP047, inside a BIDS study dataset. A lab-built NWB
in a session folder goes into a derivative dataset of that study. A session may
contain AVIs, behavioral JSON, or both. Re-running after new files arrive retains existing media, adds missing
media, and regenerates events from the complete set of JSON then available.

The implementation follows the open BEP047 specification PR and the example
dataset added by bids-standard/bids-examples PR 523 at commit
`ef0a1be0f314af89c6740622e17f3c94ec3a4b84`.

## Source mapping

| Source | Output |
| --- | --- |
| `SubjectRecord.csv` or `participants.tsv` | individual `sourcedata/raw/participants.tsv` and cohort-level BIDS `participants.tsv` |
| `YYYYMMDD_<animal1>_<animal2>/` | `sub-cohort<id>/ses-YYYYMMDD/` |
| `01_-_Self_Reward/` | `task-selfreward` |
| root-level session directory | `task-unknown` (`PROVISIONAL`, Q4) |
| `*Camera_<number>_<serial>.avi` (`<A>_<B>_...` or `Take_...` prefix) | unchanged `_recording-camera<N>_video.avi` plus measured JSON sidecar. `N` comes from the serial in `config.yaml` `cameras.serial_numbers`, else from the filename (`PROVISIONAL`, Q9). `StartTime` is the offset from the run's earliest filename timestamp, so 0 for every camera of one take |
| `*_TrialRecord_*.json` | `trial_record` rows in the common `_events.tsv` |
| `*_bhv_data_*.json` | `behavior_event` rows with unmodified numeric codes |
| `*_lever_reading_*.json` | `lever_sample` rows with sensor values |
| `*_session_info_*.json` | trial metadata merged into trial rows and the events sidecar |
| `*_supp_data_*.json` | manual reward rows plus acquisition-system metadata in the sidecar |
| `*.nwb` (lab-built tracking, masks, calibration) | copied whole to `derivatives/pipeline-samcom/sub-<cohort>/ses-<date>/sub-<cohort>_ses-<date>_behavior+image.nwb` with DANDI metadata filled in and video links pointed at the BEP047 videos, plus a JSON sidecar listing each changed field (Q8). An NWB linking a video missing from its session folder is reported as `UNCONVERTED` and not written |
| calibration files, `.transfer/`, `.DS_Store` | reported and ignored |

Two videos landing on the same `recording-camera<N>` fail their session rather
than overwrite each other.

## The lab-built NWB

The NWB is copied byte for byte and then edited in place with `h5py`, so every
group the lab wrote survives, extension types included (`ndx-pose`
`CalibratedCamera`, `ndx-multisubjects` `SubjectsTable`). The edits are:

| Field | Value | Source |
| --- | --- | --- |
| `general/subject/subject_id` | `cohort1` (was `dyad1`) | the BIDS subject label, from `SubjectRecord.csv` |
| `general/session_id` | `20261105` (was `20261105T111111`) | the BIDS session label |
| `general/subject/species`, `sex` | `Callithrix jacchus`, `F` | `config.yaml` (Q2), `SubjectRecord.csv` (`O` when the cohort's sexes differ) |
| `general/subject/age` | `P3Y4M13D/P7Y6M4D` (was `P3Y/P7Y`) | youngest/oldest age at the session date, from the birth dates |
| `general/subject/description` | the lab's text plus the cohort roster | `SubjectRecord.csv` |
| `general/institution`, `general/lab` | `Yale University`, `Chang lab` (was `Saxena lab`) | `config.yaml` (Q8) |
| `general/experimenter`, `general/experiment_description`, `session_description` | filled only when the lab left them empty | `config.yaml` |
| `session_start_time`, `timestamps_reference_time` | kept, localized to `project.timezone` only when naive | the lab file, Q6 |
| `general/devices/models/<model>` and each camera's `model` link | `OptiTrack PrimeX 13` for cameras 1-6 | `config.yaml` `cameras` (Q6) |
| `acquisition/*/external_file` | relative path to the BEP047 video, for example `../../../../sourcedata/rawbids/sub-cohort1/ses-20261105/beh/sub-cohort1_ses-20261105_task-unknown_recording-camera1_video.avi` | the video's output name, matched by source filename |
| `general/notes` | the lab's notes plus a paragraph naming every change | the converter |

The identifier, the lab's `SubjectsTable` (`obj0`/`obj1`), and all data stay as
the lab wrote them. Output `object_id`s for added groups derive from the lab
identifier, so reruns write the same file. NWB files older than 2.9 have no
`DeviceModel`, and get the deprecated `manufacturer` and `model_name` device
attributes instead.

Trial-relative event and lever clocks are normalized to session time by adding
the cumulative terminal time of preceding trials. `source_time` and
`time_reference` preserve the original clock for later correction. Unknown
numeric meanings are not guessed: their raw values remain in the TSV, and a
future codebook can add labels without losing provenance.

## Input

```text
sourcedata/raw/
├── SubjectRecord.csv
├── YYYYMMDD_AnimalA_AnimalB/                  # may contain AVIs only
│   ├── ...-Camera_1_SERIAL.avi                # or Take_<date>_<time>-Camera_N_SERIAL.avi
│   └── sub-dyad1_ses-<datetime>_behavior_image.nwb   # since 2026-12, lab-built (Q8)
└── 01_-_Self_Reward/
    └── YYYYMMDD_AnimalA_AnimalB/              # may contain JSON only
        ├── *_TrialRecord_*.json
        ├── *_bhv_data_*.json
        ├── *_lever_reading_*.json
        ├── *_session_info_*.json
        └── *_supp_data_*.json
```

The legacy `SubjectRecord.csv` is accepted during intake. Future uploads may
instead provide `participants.tsv` with `participant_id`, `sex`,
`date_of_birth`, `cohort_id`, and `relationship` columns.

## Output

```text
<standardized>/
├── dataset_description.json        DatasetType "study"
├── README
├── .bidsignore                     dandiset.yaml
├── derivatives/
│   └── pipeline-samcom/            only once a lab NWB converted
│       ├── dataset_description.json
│       ├── README
│       ├── .bidsignore
│       └── sub-cohort1/
│           └── ses-20261105/
│               ├── sub-cohort1_ses-20261105_behavior+image.nwb
│               └── sub-cohort1_ses-20261105_behavior+image.json
└── sourcedata/
    ├── raw/
    │   ├── participants.tsv
    │   └── participants.json
    └── rawbids/
        ├── dataset_description.json
        ├── README
        ├── participants.tsv
        ├── participants.json
        └── sub-cohort1/
            ├── sub-cohort1_sessions.tsv
            └── ses-20260924/
                └── beh/
                    ├── sub-cohort1_ses-20260924_task-selfreward_events.tsv
                    ├── sub-cohort1_ses-20260924_task-selfreward_events.json
                    ├── sub-cohort1_ses-20260924_task-selfreward_recording-camera1_video.avi
                    └── sub-cohort1_ses-20260924_task-selfreward_recording-camera1_video.json
```

`sanitize_label`, `derive_task_label`, and `discover_sessions` are the single
implementation points for entity sanitization, task naming, and session/cohort
identity respectively.

## Run

```bash
python3 labs/chang/code/convert_raw_to_bids.py \
  --input /data/000517/sourcedata/raw \
  --output /data/000556 \
  --config labs/chang/code/config.yaml
```

Use `--overwrite` to replace existing media after a corrected source upload.
`--results <file>` writes the session folders left unconverted as
`{"pending": {...}, "failed": {...}}`, which dispatch reads. A folder with no
video or recognized JSON yet is pending. A folder matching no cohort, or whose
videos collide, has failed. The command exits 1 when any session failed or
session folders were found but none converted. An input with no session folders
exits 0.
Without it, existing media are skipped, newly available media are copied, and
events are refreshed. A run over a single session folder merges its row into an
existing `sub-<cohort>_sessions.tsv`, which dispatch seeds from the standardized
dandiset. FFmpeg's `ffprobe` must be on `PATH`.
