# `convert_luc3d_to_bids.py`

Converts one Talmo lab LUC3D collection of dandiset `000641` into a BIDS study dataset. The videos become a raw BIDS dataset following [BEP047](https://github.com/bids-standard/bids-specification/pull/2231). The pose products go under `derivatives/` in their native formats.

| Dataset key | Source collection | Standardized dandiset |
| --- | --- | --- |
| `mouse-dyad-10m` | `sourcedata/raw/luc3d/MouseDyad-10M` | `000643` |
| `slap-2m` | `sourcedata/raw/luc3d/SLAP-2M` | `000642` |

Nothing is re-encoded or rewritten. Every video and pose file is copied byte-for-byte under a BIDS name. Each video's JSON sidecar records what the file holds and where it came from. Metadata that many files share is written once, at the root of their dataset, and reaches them by the BIDS inheritance principle (see "Sidecars").

## Target structure

```
<standardized>/                          DatasetType "study"
  dataset_description.json
  README
  docs/                                  the lab's README, manifest, quality tables and subject tables
  sourcedata/
    mice.tsv  mice.json                  the individual mice (see below)
    rawbids/                             DatasetType "raw"
      dataset_description.json  README  participants.tsv  participants.json
      video.json  scans.json  sessions.json   shared by every video, scans.tsv and sessions.tsv
      sub-181313x181321/
        sub-181313x181321_sessions.tsv
        ses-20250827141755/
          sub-181313x181321_ses-20250827141755_scans.tsv
          beh/
            sub-181313x181321_ses-20250827141755_recording-21241563_video.mp4   (+ .json)
            ...
  derivatives/
    pipeline-luc3d/                      DatasetType "derivative"
      dataset_description.json  README
      .bidsignore
      models/                            the SLEAP models, verbatim
      mouse_skeleton.toml                the skeleton the pose files share
      desc-predictions_pose.json  desc-arena_pose.json  calibration.json   one sidecar per kind of file
      sub-181313x181321/ses-20250827141755/        flat, no datatype folder, no sidecars
        ..._recording-21241563_desc-predictions_pose.slp   (+ .h5)
        ..._desc-arena_pose.h5
        ..._calibration.toml
        ..._desc-board_calibration.toml
        ..._desc-detections_calibration.h5
```

The raw BIDS dataset sits in `sourcedata/rawbids/`, as in the Kemere conversion. Everything else, including the lab's own documents, sits in the derivative. `tests/expected_output/` holds a complete small example of both datasets.

## Mapping, MouseDyad-10M

`<ses>` stands for `sub-<pair>_ses-<session>`. "derivative" means `derivatives/pipeline-luc3d`.

| Source | Output |
| --- | --- |
| `sessions/<s>/<serial>/<serial>-<ts>.mp4` | `sourcedata/rawbids`, `<ses>_recording-<serial>_video.mp4` |
| `sessions/<s>/<serial>/<serial>-<ts>.slp` and `.analysis.h5` | derivative, `<ses>_recording-<serial>_desc-predictions_pose.slp` and `.h5` |
| `sessions/<s>/<ts>_points3d_translated_rotated_metric.h5` | derivative, `<ses>_desc-arena_pose.h5`. Also the source of the animal pair. |
| `sessions/<s>/calibration/*_calibration.toml` | derivative, `<ses>_calibration.toml`. Each camera's block is also merged into its video sidecar. |
| `sessions/<s>/calibration/*_cboard.toml` | derivative, `<ses>_desc-board_calibration.toml` |
| `sessions/<s>/calibration/*_calibration.metadata.h5` | derivative, `<ses>_desc-detections_calibration.h5` |
| `models/**` | `derivatives/pipeline-luc3d/models/**`, verbatim |
| `README.md`, `manifest.csv`, `qc_sessions.csv`, `qc_views.csv` | The study's `docs/`, since they describe the videos and the pose alike. The CSV tables are written as TSV, with `n/a` in empty cells. The README is headed by a note that it describes the deposit's layout, not the study's. |
| `mouse_skeleton.toml` | `derivatives/pipeline-luc3d/`, beside its `dataset_description.json`, verbatim, since it concerns the pose alone. Its nodes and edges are also in the root sidecar of each pose kind. |
| anything else | reported in the run summary and not converted |

## Mapping, SLAP-2M

`<ses>` stands for `sub-<cohort>_ses-<session>`. `<cam>` is the camera folder.

| Source | Output |
| --- | --- |
| `<cam>/<cam>-<ts>-0000_h264_CRF20_denoised.mp4` | `sourcedata/rawbids`, `<ses>_recording-<cam>_video.mp4` |
| `<cam>/*.predictions.proofread.slp` and `.slp.analysis.h5` | derivative, `<ses>_recording-<cam>_desc-proofread_pose.slp` and `.h5` |
| `<cam>/*.mp4.predictions.slp` (side and sideL) | derivative, `<ses>_recording-<cam>_desc-predictions_pose.slp` |
| `<cam>/*.reprojections.slp` and `.slp.h5` | derivative, `<ses>_recording-<cam>_desc-reprojections_pose.slp` and `.h5` |
| `points3d.h5` | derivative, `<ses>_desc-camera_pose.h5` |
| `aligned_points3d.h5` | derivative, `<ses>_desc-arena_pose.h5` |
| `aligned_cage_points3d.h5` | derivative, `<ses>_desc-arenalandmarks_pose.h5` |
| `reprojections.h5` | derivative, `<ses>_desc-reprojections_pose.h5` |
| `calibration.toml` | derivative, `<ses>_calibration.toml`. Each camera's block is also merged into its video sidecar. |
| `alignment.toml` | derivative, `<ses>_desc-arena_calibration.toml` |
| `master_sheet.tsv` | per-session columns of each `sub-<cohort>_sessions.tsv`. Copied into the study's `docs/` with `n/a` in empty cells. |
| `models/**` and the other documents | as in MouseDyad-10M |
| `<cam>/*.predictions.proofread.slpanalysis.h5` (three stray files) and anything else | reported in the run summary and not converted |

## Naming decisions

Each one lives in a single function of `convert_luc3d_to_bids.py`.

| Decision | Rule | Function |
| --- | --- | --- |
| MouseDyad-10M subject | One subject per unique pair of animals. The two animal IDs, sorted and joined by `x`. `181321` with `181313` is `sub-181313x181321`. | `dyad_subject_label` |
| Animal ID | A track name such as `181321_0` is `<animal ID>_<number of tail marks>`. Only the ID identifies the animal. | `split_track_name` |
| SLAP-2M subject | One subject per combination of animals, as far as the lab's session table tells them apart. That table gives only the number of white, agouti and black mice, so the label is those counts: one white and one black mouse is `sub-cohortW1A0B1`. A BIDS label cannot hold a hyphen, hence no `cohort-`. Sessions with equal counts share a subject even if different animals of a color took part. The 74 sessions fall into 9 cohorts. | `slap_cohort_label` |
| MouseDyad-10M session | Folder name without the underscore. `20250827_141755` is `ses-20250827141755`. | `dyad_session_label` |
| SLAP-2M session | Folder name reordered from `MMDDYYYYHHMMSS` to ISO order. `10072022120554` is `ses-20221007120554`. | `slap_session_label` |
| Camera | The camera folder name as the `recording` entity. | `recording_label` |
| `acq_time` | The timestamp in the video names (MouseDyad-10M) or the session folder (SLAP-2M), without a timezone. | `iso_from_label` |

## Tables from the lab

The lab sent three tables after the deposit. They are committed beside the converter as TSV, re-delimited from the CSV the lab sent, and copied into each study's `docs/`.

| File | Used for |
| --- | --- |
| `mousedyad10m_subjects.tsv` | One row per animal: sex, strain, genotype, manipulation, coat color and date of birth. Its `sex` is checked against the track order of every session, and a disagreement fails the session. Its `date_of_birth` gives each animal's age on the day of every session. |
| `mousedyad10m_sessions_subjects.tsv` | The lab's session to animal map. A session whose 3D file names different tracks is reported. |
| `slap2m_sessions_animals.tsv` | Its coat-color counts decide each session's subject. The lab cannot recover which animals were in which session, so its `animal_ids (fill in)` column stays empty and is not read. |

To backfill, edit the TSV. Empty cells are written `n/a`. The registered dispatch command names each table through `--tables`, so dispatch hashes them and the next cron run reprocesses every session of that dataset. By hand, rerun with `--overwrite`. The converter drops parenthetical remarks from a value and reads a value starting with `UNKNOWN` as missing.

MouseDyad-10M session `20250904_183921` is listed under `excluded_sessions` in `config.yaml` and is not converted. The lab excluded it from the paper and the release.

## The individual mice

Subjects in `rawbids/` are pairs (MouseDyad-10M) or cohorts (SLAP-2M), so `participants.tsv` has no row per animal. `sourcedata/mice.tsv`, with its `mice.json`, lists the animals themselves. It is rebuilt from the lab's tables on every run.

- **MouseDyad-10M:** one row per animal, from the lab's subject table: ID, strain, genotype, manipulation, sex, coat color, date of birth, age at the first and last session, and session counts. The four males are wild-type CD-1. The five females are Esr1-Cre heterozygotes that received a viral ablation of Esr1+ PAG neurons before the recordings.
- **SLAP-2M:** the lab gave the mice no IDs and did not match them across days. Each row is a placeholder for one mouse of one coat color on one day, such as `20221007white2`. A day gets as many rows per color as the largest number of mice of that color seen together in one session. That is the fewest mice the sessions require, not a count of the animals used: the table has 14 rows and the lab used 16 mice. A mouse of the same color on another day may be the same animal, as `mice.json` says.

### What is known per animal, and what is a placeholder

| | MouseDyad-10M | SLAP-2M |
| --- | --- | --- |
| Identity | Animal IDs | None. Cohorts by coat-color counts, and per-day placeholder mice. |
| Strain | CD-1, bred in the lab's colony | By coat color. Black is C57BL/6J. White is CD-1 or BALB/c, which the records do not tell apart. Agouti is most likely the lab's Esr1-flox line. |
| Supplier | `strain` holds only the strain name. `strain_supplier` and `strain_supplier_code` hold the supplier and its catalog code. | The same three columns, with `strain_url` in `mice.tsv` linking each supplier's page. |
| Genotype | Per animal | Wild type, except agouti, most likely Esr1-flox with no Cre cross |
| Sex | Per animal, in `mice.tsv`. `participants.tsv` has no `sex` column, which BIDS only recommends, since a pair has no single sex. `male_id` and `female_id` name each animal. | No `sex` column in `participants.tsv` either. Each placeholder mouse in `mice.tsv` is `U` (unknown): one mouse was female and the rest male, and the sessions she is in are not recorded. |
| Age | Exact, from each date of birth, as ISO 8601 days per session | A range in ISO 8601 weeks per coat color, since the lab has only estimated dates of birth |

The SLAP-2M strain groups, genotypes and age ranges are in `coat_groups` of `config.yaml`, with the lab's wording beside them.

## Sidecars

Metadata shared by many files is written once, at the root of their dataset. By the BIDS inheritance principle, a sidecar applies to every file below it whose name holds its entities and suffix. A file's own sidecar, where it has one, overrides it key by key.

| Sidecar | Holds |
| --- | --- |
| `rawbids/video.json` | What every video shares: `StartTime`, the camera make and model, `Synchronization` and (SLAP-2M) `SourceEncoding`. The last two are not part of BIDS and say so. |
| each video's own `.json` | The BEP047 media fields measured with `ffprobe`, the camera serial number or position, `SourceFile`, `SourceTimestamp` (the timestamp in that file's name) and the camera's `CameraCalibration` block. |
| `rawbids/scans.json`, `rawbids/sessions.json` | The columns of every `scans.tsv` and every `sessions.tsv`. |
| one per kind at the derivative's root, such as `desc-arena_pose.json` | The kind's description, `Units` and the skeleton. All calibration files share `calibration.json`, since BIDS allows one applicable sidecar per directory level. |

The ffprobe fields stay per video. They measure each file, and a converter that sees one session at a time cannot know they agree across the dataset, although on the real data most of them do.

Derivative files have no sidecar of their own. What varies between them is already in the raw dataset: each session's frame rate in its video sidecars, and its source folder and (MouseDyad-10M) track names in `sessions.tsv`.

`StartTime` is 0 for every camera. BEP047 requires the field whenever the `recording` entity is used. The cameras are stated to be synchronized, and no file in the deposit carries per-frame timestamps or per-camera offsets.

## Running it

```bash
python3 code/convert_luc3d_to_bids.py \
    --input  ember-incoming/000641 \
    --output ember-standardized/000643 \
    --config code/config.yaml \
    --dataset mouse-dyad-10m
```

| Flag | Meaning |
| --- | --- |
| `--dataset` | Dataset key of `config.yaml` |
| `--overwrite` | Reconvert sessions that already have output |
| `--jobs` | Parallel sessions. One per CPU by default. |
| `--link` | `copy` (default), `hardlink` or `symlink`. How files are placed. |
| `--ffprobe` | Path to `ffprobe` |
| `--tables` | The lab tables the config names. Beside the config by default. |
| `--results` | Write the sessions left unconverted as `{"pending": {...}, "failed": {...}}` |

Sessions convert in parallel. Per-session memory is small, since the converter reads HDF5 shapes and metadata and never loads pose arrays or decodes video.

A session is skipped when its `scans.tsv` exists, which is written last. A MouseDyad-10M session without its 3D file is reported as pending, because that file is the only source of the animal pair. A session whose camera folders do not match its calibration file fails.

`participants.tsv` and each `sessions.tsv` are merged by key, so a run that converts only new sessions keeps the rows of earlier runs.

## Validation

CI checks this on every change. `tests/test_bids_validity.py` runs the BIDS validator on the study root, `sourcedata/rawbids/` and the derivative, each from its own root, and fails on any error. It reads the BEP047 schema from the preview build of the proposal's pull request, the way `bids-examples` does for proposals in development:

```
https://bids-specification--2231.org.readthedocs.build/en/2231/schema.json
```

That address follows the pull request as it changes, so a change to the proposal can fail the test without any change here. Set `BIDS_SCHEMA` to validate against another schema, such as a local export where that host cannot be reached.

BEP047 is not in a released BIDS schema, so validate against the schema of the proposal branch. Validate the study root, then each dataset inside it from its own root.

```bash
bids-validator-deno ember-standardized/000643/sourcedata/rawbids --schema <BEP047 schema.json>
```

Checked on 2026-12-02 with validator 3.0.2 and the schema built from BEP047 PR head `61fdc19`. The root sidecars came later (Request 21) and are checked by CI alone. The input was one real session of each collection, converted with its real sidecars and tables, with the video and pose bytes replaced by placeholders.

| Dataset | Result |
| --- | --- |
| `sourcedata/rawbids/` | No errors. One warning, for the recommended `HEDVersion` and `SourceDatasets` keys. |
| study root | No errors. The same warning. |
| `derivatives/pipeline-luc3d/` | No errors. Its `.bidsignore` lists `/models`, `/mouse_skeleton.toml`, `*_pose.*` and `*_calibration.*`, which BIDS has no rule for. Without it every such file is `NOT_INCLUDED`, whatever it is named and whether or not it sits in a `beh/` folder. It now also lists `/calibration.json`, the shared calibration sidecar. |

The `.bidsignore` exists only at the derivative's root. The study root and `sourcedata/rawbids/` need none. This follows the OpenNeuroDerivatives datasets, which pair a derivative `dataset_description.json` with a `.bidsignore` for their out-of-schema files.

DANDI's own validation of the upload is still untested. See Q12 in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md).
