# `convert_luc3d_to_bids.py`

Converts one Talmo lab LUC3D collection of dandiset `000641` into a BIDS study dataset. The videos become a raw BIDS dataset following [BEP047](https://github.com/bids-standard/bids-specification/pull/2231). Each session's pose goes into one NWB file under `derivatives/`, written with [`ndx-pose`](https://github.com/rly/ndx-pose). The camera calibration files and the models stay beside it in their native formats.

| Dataset key | Source collection | Standardized dandiset |
| --- | --- | --- |
| `mouse-dyad-10m` | `sourcedata/raw/luc3d/MouseDyad-10M` | `000643` |
| `slap-2m` | `sourcedata/raw/luc3d/SLAP-2M` | `000642` |

No video is re-encoded. Every video, calibration file and model is copied byte-for-byte under a BIDS name. Each video's JSON sidecar records what the file holds and where it came from. Metadata that many files share is written once, at the root of their dataset, and reaches them by the BIDS inheritance principle (see "Sidecars").

The pose is not copied. Every value of the lab's 2D, 3D, reprojection and score arrays is written into the session's NWB file at the float64 precision of its source file (see "The NWB file"). The lab's own pose files stay in the incoming dandiset `000641`.

## Target structure

```
<standardized>/                          DatasetType "study"
  dataset_description.json
  README
  .bidsignore                            lists dandiset.yaml, which dandi keeps at this root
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
      calibration.json                   describes every calibration file below
      sub-181313x181321/ses-20250827141755/        flat, no datatype folder, no sidecars
        ..._behavior+image.nwb           the session's pose (see "The NWB file")
        ..._calibration.toml
        ..._desc-board_calibration.toml
        ..._desc-detections_calibration.h5
```

The raw BIDS dataset sits in `sourcedata/rawbids/`, as in the Kemere conversion. The pose, calibration and models sit in the derivative, and the lab's own documents in the study's `docs/`. `tests/expected_output/` holds a complete small example of both datasets, with the outline of each NWB file in `tests/expected_nwb.json`.

## Mapping, MouseDyad-10M

`<ses>` stands for `sub-<pair>_ses-<session>`. "derivative" means `derivatives/pipeline-luc3d`. "NWB" means `<ses>_behavior+image.nwb` in the derivative.

| Source | Output |
| --- | --- |
| `sessions/<s>/<serial>/<serial>-<ts>.mp4` | `sourcedata/rawbids`, `<ses>_recording-<serial>_video.mp4`. The NWB links it as `acquisition/video_<serial>`. |
| `sessions/<s>/<serial>/<serial>-<ts>.analysis.h5` | NWB. 2D track `t` is `PoseEstimation_<serial>` in the container of the animal of that track. Its instance scores, tracking scores and track occupancy are `TrackScores_<animal>_<serial>`. |
| `sessions/<s>/<serial>/<serial>-<ts>.slp` | Not read. It holds the same predictions as the `.analysis.h5` SLEAP exported from it. |
| `sessions/<s>/<ts>_points3d_translated_rotated_metric.h5` | NWB. Track `t` is the 3D series of `MultiCameraPoseEstimation_<animal>`. Also the source of the animal pair and the frame rate. |
| `sessions/<s>/calibration/*_calibration.toml` | derivative, `<ses>_calibration.toml`. Each camera's block is also the NWB device `camera_<serial>`, and is merged into its video sidecar. |
| `sessions/<s>/calibration/*_cboard.toml` | derivative, `<ses>_desc-board_calibration.toml` |
| `sessions/<s>/calibration/*_calibration.metadata.h5` | derivative, `<ses>_desc-detections_calibration.h5` |
| `models/**` | `derivatives/pipeline-luc3d/models/**`, verbatim |
| `README.md`, `manifest.csv`, `qc_sessions.csv`, `qc_views.csv` | The study's `docs/`, since they describe the videos and the pose alike. The CSV tables are written as TSV, with `n/a` in empty cells. The README is headed by a note that it describes the deposit's layout, not the study's. |
| `mouse_skeleton.toml` | `derivatives/pipeline-luc3d/`, beside its `dataset_description.json`, verbatim. Its nodes and edges are also `Skeletons/mouse` in every NWB. |
| anything else | reported in the run summary and not converted |

## Mapping, SLAP-2M

`<ses>` stands for `sub-<cohort>_ses-<session>`. `<cam>` is the camera folder.

| Source | Output |
| --- | --- |
| `<cam>/<cam>-<ts>-0000_h264_CRF20_denoised.mp4` | `sourcedata/rawbids`, `<ses>_recording-<cam>_video.mp4`. The NWB links it as `acquisition/video_<cam>`. |
| `<cam>/*.predictions.proofread.slp.analysis.h5` (six cameras) | NWB. 2D track `t` is `PoseEstimation_<cam>` in `MultiCameraPoseEstimation_track<t>`, with its scores in `TrackScores_track<t>_<cam>`. |
| `<cam>/*.mp4.predictions.slp` (side and sideL) | NWB, read with `sleap-io`. The camera's tracks share `PoseEstimation_<cam>_slot<i>` containers beside the animals' containers, with `TrackScores_slot<i>_<cam>` (see "Tracks that are not an animal's"). |
| `reprojections.h5` | NWB. Track `t` in camera `<cam>` is `PoseEstimation_<cam>_reprojection` in `MultiCameraPoseEstimation_track<t>`, for all eight cameras. |
| `<cam>/*.reprojections.slp.h5` | NWB. Its point scores are the `confidence` of the reprojection series, and its other scores `TrackScores_track<t>_<cam>_reprojection`. Its points repeat `reprojections.h5` (see "Checked on real files"). |
| `aligned_points3d.h5` | NWB. Track `t` is the 3D series of `MultiCameraPoseEstimation_track<t>`, in the arena frame. |
| `points3d.h5` | NWB. Track `t` is `MultiCameraPoseEstimation_track<t>_calibrationframe`, in the frame of the camera calibration. |
| `aligned_cage_points3d.h5` | NWB, the table `ArenaLandmarks` |
| `<cam>/*.predictions.proofread.slp`, `<cam>/*.reprojections.slp` | Not read. Each holds the same points and scores as the analysis file beside it. |
| `calibration.toml` | derivative, `<ses>_calibration.toml`. Each camera's block is also the NWB device `camera_<cam>`, and is merged into its video sidecar. |
| `alignment.toml` | derivative, `<ses>_desc-arena_calibration.toml` |
| `master_sheet.tsv` | per-session columns of each `sub-<cohort>_sessions.tsv`. Copied into the study's `docs/` with `n/a` in empty cells. |
| `models/**` and the other documents | as in MouseDyad-10M |
| `<cam>/*.predictions.proofread.slpanalysis.h5` (three stray files) and anything else | reported in the run summary and not converted |

A camera that has a `.slp` without the analysis file the NWB is written from fails its session, so that no 2D pose is left out silently. No camera of the deposit is like that.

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
| NWB file | `sub-<subject>_ses-<session>_behavior+image.nwb` in the derivative's session folder. `+image` marks the videos it links. | `nwb_path` |
| NWB `identifier` | A UUID5 of the dataset key and the session label, so a rerun writes the same identifier. | `nwb_identifier` |

## The NWB file

One file per session, `sub-<subject>_ses-<session>_behavior+image.nwb`, written with `pynwb` (NWB 2.11) and `ndx-pose` 0.4.0. It follows the approved plan in [`../prompts/nwb-plan.md`](../prompts/nwb-plan.md). The goal is a file that viewers such as Neurosift can show: every stream is a standard type, every object carries a description, and a remote reader can list the file and fetch a window of a series without downloading it.

```
NWBFile  identifier=<uuid5>  session_id="20250827141755"
  session_start_time  2025-08-27T14:18:04-04:00     timezone PROVISIONAL (Q9)
  general/subject  Subject   the pair or cohort, sex U or O, age as a range, the animals in its description
  general/devices
    models/Blackfly S                     DeviceModel, manufacturer FLIR
    camera_<label>                        CalibratedCamera: intrinsic matrix, distortion, rotation, translation
  acquisition
    video_<label>                         ImageSeries, external, linking the BEP047 video by relative path
  processing/behavior
    Skeletons/mouse                       15 nodes, 14 edges
    MultiCameraPoseEstimation_<animal>    one per animal
      <node> ...                          3D PoseEstimationSeries, (frames, 3) float64
      PoseEstimation_<label> ...          the animal's 2D in one camera, (frames, 2) float64 with confidence
      PoseEstimation_<label>_reprojection      SLAP-2M: its 3D reprojected into one camera
    MultiCameraPoseEstimation_track<t>_calibrationframe    SLAP-2M: its 3D in the calibration frame
    TrackScores_<animal>_<label>          TimeSeries (frames, 3): instance score, tracking score, occupancy
    TrackScores_track<t>_<label>_reprojection    SLAP-2M: the scores of the lab's reprojection file
    PoseEstimation_<label>_slot<i>        2D tracks that are not an animal's, one after another
    TrackScores_slot<i>_<label>           their scores, and the number of the track that holds each frame
    ArenaLandmarks                        SLAP-2M: table of the arena landmarks, x, y, z in mm
```

`<label>` is the BIDS `recording` entity, a camera serial number or position. `<animal>` is the animal ID in MouseDyad-10M (`181321`) and `track<t>` in SLAP-2M, whose mice have no IDs.

### Which track is which animal

| Collection | Rule | Status |
| --- | --- | --- |
| MouseDyad-10M, 3D | The track name holds the animal ID, `181321_0`. | From the files |
| MouseDyad-10M, 2D | Track `t` is the animal of sex `track_sexes[t]`, male then female. | `PROVISIONAL` (Q10). The dataset card says so. The 2D files do not. |
| SLAP-2M, proofread 2D | Track `t` is the animal of 3D track `t`. | `PROVISIONAL` (Q16). The 3D was triangulated from the proofread 2D. |
| SLAP-2M, side and sideL | A track is a fragment the tracker followed, not an animal. The tracks share slots beside the animals' containers. | Requester's decisions (Requests 25 and 28) |

The track order names the animals only when a camera's file has one track per animal. When it has another number, none of its tracks is assigned, and they go beside the animals' containers in slots, as the side-camera tracks do. The run report names the camera. One file of the deposit is like that: camera `21372316` of MouseDyad-10M session `20250904_140306`, whose 2D broke into 12 tracks. All 444 proofread SLAP-2M files have exactly the 3D's tracks.

### Tracks that are not an animal's

A side camera's file holds up to 690 tracks, half of them 12 frames or shorter, and the side cameras of the deposit hold 16,898. They do not get a container each (Request 28). The tracks of a camera share slots:

- A slot is a `PoseEstimation_<label>_slot<i>` with its `TrackScores_slot<i>_<label>`. Its series span the video from frame 0, like every other series of the file.
- A track is alive from its first to its last frame. It takes the lowest slot that is free at its first frame and keeps it to its last. Tracks are placed in the order of their first frames, the lower track number first among equals (`assign_slots`).
- A camera so has as many slots as it has tracks alive at once. In each of the 148 side-camera files that is the session's number of animals, which makes 252 slots in the deposit.
- The last column of `TrackScores_slot<i>_<label>` is the number of the track that holds each frame, counted from 0 in the order of the camera's file. Every value of a slot is NaN in a frame where it holds no track.
- A slot is not an animal. Where one track ends and the next begins, nothing says they are the same mouse.

To read track `k` of a camera, find the frames of the slot that holds it:

```python
scores = behavior["TrackScores_slot0_side"].data[:]
frames = numpy.flatnonzero(scores[:, -1] == k)
```

A container per track was built first and replaced. In the busiest session, `10072022145420` with 1,346 side tracks, it made a file of 371 MB with 24,002 groups, which `pynwb` took 130 s to open and a remote reader had to fetch 124 MB of to list. `processing/behavior` had 2,758 children there, of which Neurosift's object list reads the first 200. With slots the same session is 269 MB with 1,256 groups, opens in 6 s, lists from 12 MB, and has 82 children.

### Values, units and time

- Every pose value, score and calibration number is float64, as in its source file. The `ndx-pose` schema names float32, which HDMF treats as a minimum. Missing points stay NaN.
- 2D is in pixels, with (0, 0) at the centre of the top-left pixel, as SLEAP stores points. MouseDyad-10M 3D is in metres in the lab's arena frame. SLAP-2M 3D is in millimetres, once in the arena frame and once in the calibration frame.
- SLEAP's point score is the `confidence` of each 2D series, stored as SLEAP wrote it. It exceeds 1 for some points, up to 1.36 in the sessions checked. It is 0 for a node SLEAP did not place and NaN in a frame without the animal.
- Every series starts at 0 and runs at the session's frame rate, so frame `k` of every camera and of the 3D is at `k / rate`. The rate is `recording_frame_rate` of the 3D file in MouseDyad-10M and the videos' shared `VideoFrameRate` in SLAP-2M. A track that is not an animal's starts at its own first frame.
- MouseDyad-10M cameras differ by a few frames, and the 3D has as many frames as the shortest one. Each series keeps its own length.
- The rotation of each `CalibratedCamera` is the calibration's Rodrigues vector as a matrix. The conversion uses NumPy and agrees with OpenCV's `Rodrigues` to 4e-16 on the 13 cameras of two real sessions.

### What is provisional in the file

Each of these is marked `PROVISIONAL` in the description it affects, with its question number. `general/notes` of every file points to [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md).

- The timezone of `session_start_time`, `America/New_York` (Q9).
- The assignment of 2D tracks to animals (Q10, Q16).
- MouseDyad-10M: the calibration's world frame is not the arena frame of the 3D, and the deposit states neither the transform nor the unit of the translation (Q15). The cameras' extrinsics cannot be used to project this 3D into the videos.
- `source_software` of the 3D is "LUC3D", the project that released the data. The preprint names no triangulation tool (Q11).
- SLAP-2M: how the scores of the reprojection files are computed (Q17).

### How it is stored

- A series of 1,024 frames or more is cut into chunks of 16,384 frames and gzipped, with the shuffle filter. A shorter one is one contiguous block, since HDF5's index of a chunked dataset is larger than what compression saves on it.
- The big arrays are written last (`DeferredArray`), and HDF5's metadata is allocated in blocks of 1 MiB. Everything a reader needs to list the file then sits at its start. Listing the 335 MB file of a real MouseDyad-10M session reads 1.8 MB from its first megabytes. With HDF5's defaults the same listing touched 91 MB scattered through the file.
- The NWB is written under a temporary name and moved into place, so a failed write leaves no partial file. It is written before `scans.tsv`, whose presence marks the session as converted.
- NWB mints random object IDs and HDF5 bytes differ between library versions, so a rerun does not reproduce the file byte for byte. The tests compare an outline of each file instead (`tests/nwb_summary.py`).

### Checked on real files

Five real sessions were converted and each NWB compared with the lab's files, array by array: 331 million values, all identical and all float64. They are MouseDyad-10M `20250827_141755` and `20250904_140306`, and SLAP-2M `10192022175658`, `10072022142111` and `10072022145420`.

- A `.slp` holds the same points and scores as its analysis file, bit for bit, for the MouseDyad-10M predictions, the SLAP-2M proofread files and the SLAP-2M reprojection files. This is why the `.slp` files are not read.
- A camera's own reprojection file repeats `reprojections.h5` to within 1.2e-13 pixels, a rounding difference. It leaves out a few points that `reprojections.h5` has, all outside the image where checked, and scores every point. The NWB takes the points from `reprojections.h5` and the scores from the camera's file. A difference above 1e-6 pixels is reported.
- `aligned_points3d.h5` is `R (p - t)` of `points3d.h5`, with `R` and `t` from `alignment.toml`. The converter checks this per session and says so in the series' `reference_frame`, or reports the session.
- `sleap-io`'s whole-file array is float32, while the side-camera files hold float64. The converter reads them instance by instance, which keeps float64.
- Every track of a side camera, and of the 12-track MouseDyad-10M camera, sits whole in one slot at its own frames, and every other value of the slots is NaN. Each camera has as many slots as it has tracks alive at once: 2, 3 and 4 in the three SLAP-2M sessions, which is their number of mice, and 2 for the MouseDyad-10M camera.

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
| `calibration.json` at the derivative's root | What each kind of calibration file is. All calibration files share it, since BIDS allows one applicable sidecar per directory level. |

The ffprobe fields stay per video. They measure each file, and a converter that sees one session at a time cannot know they agree across the dataset, although on the real data most of them do.

The calibration files have no sidecar of their own, and the NWB file describes itself. What varies between sessions is also in the raw dataset: each session's frame rate in its video sidecars, and its source folder and (MouseDyad-10M) track names in `sessions.tsv`.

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

Sessions convert in parallel, but write their NWB files one at a time. h5py serializes every HDF5 call, so writing side by side gains nothing, and taking turns keeps one session's pose in memory at a time. The converter peaks at about 1.8 GB for a MouseDyad-10M session of 180,000 frames, and at as much for the busiest SLAP-2M session. It stays there over several sessions in one run, since each session's arrays are collected before the next is built. A real MouseDyad-10M session converts in about 25 s and the busiest SLAP-2M session in about 35 s, apart from copying the videos. No video is decoded.

A session is skipped when its `scans.tsv` exists, which is written last, after the NWB. A MouseDyad-10M session without its 3D file is reported as pending, because that file is the only source of the animal pair. A session whose camera folders do not match its calibration file fails, and so does one whose NWB cannot be written.

`participants.tsv` and each `sessions.tsv` are merged by key, so a run that converts only new sessions keeps the rows of earlier runs.

## Validation

### BIDS

CI checks this on every change. `tests/test_bids_validity.py` runs the BIDS validator on the study root, `sourcedata/rawbids/` and the derivative, each from its own root, and fails on any error. An empty file stands in at each NWB path, since the committed tree holds the outline of each NWB file, not the file. It reads the BEP047 schema from the preview build of the proposal's pull request, the way `bids-examples` does for proposals in development:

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

The derivative's `.bidsignore` now also lists `*.nwb`. Checked on 2026-12-13 with validator 3.1.1 and its built-in schema, which is enough for the derivative, since it holds no BEP047 file: no errors with the line, and `NOT_INCLUDED` for each NWB file without it. It keeps `*_pose.*` for the native pose files that stay on the archive until dispatch deletes them (see `retired` in `dispatch/sessions.json`).

The derivative's `.bidsignore` follows the OpenNeuroDerivatives datasets, which pair a derivative `dataset_description.json` with a `.bidsignore` for their out-of-schema files. The study root has one too, listing `dandiset.yaml`, the file `dandi upload` needs at the dandiset root. Without it `dandi validate` reports that file as `BIDS.NOT_INCLUDED`. `sourcedata/rawbids/` needs none.

### NWB and DANDI

`tests/test_nwb.py` validates each mock NWB file with `pynwb` and inspects it with NWB Inspector under DANDI's configuration, on every change.

Checked on 2026-12-13 on five real sessions converted from `000641`, with `pynwb` 4.2.0, `ndx-pose` 0.4.0, NWB Inspector 0.7.2 and `dandi` 0.85.0:

| Check | Result |
| --- | --- |
| `pynwb.validate` | No errors in any of the five files. |
| NWB Inspector, DANDI configuration | Nothing for any of the five files. |
| `dandi validate` on each study root, with a `dandiset.yaml` in place | "No errors found" for both studies. The BIDS part passes and the NWB files are inspected. It lists only two keys BIDS recommends in the study's `dataset_description.json`, `HEDVersion` and `SourceDatasets`. It took 14 s for the two MouseDyad-10M sessions and 48 s for the three SLAP-2M sessions. |
| External video links | Each `external_file` resolves from the NWB to the video in `sourcedata/rawbids/`, four levels up. NWB Inspector checks this and flags nothing. |

Not checked from the build sandbox: opening a file in Neurosift, and the upload itself. Q12 in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md) tracks both.

### What to expect in Neurosift

The plan gates the batch on opening one converted session in Neurosift, and `neurosift.app` cannot be reached from the build sandbox. What follows was read from its source instead, the `main` branch of `flatironinstitute/neurosift` on 2026-12-13, and from applying its rules to the five converted real sessions. The viewer changes often, so the requester's own look decides.

- **The 3D:** the pose view, "Pose overlay", takes a `PoseEstimation` that holds `PoseEstimationSeries`. `MultiCameraPoseEstimation` does not inherit from `PoseEstimation`, so it gets no pose view. Its 3D series open one at a time, as x, y and z traces over time. The "XY" view of a `SpatialSeries` takes two columns only.
- **The 2D:** every per-camera `PoseEstimation` matches the pose view, whether it sits inside an animal's container or beside it. The view takes its time base from `starting_time` and `rate`, which is how every series here is timed. It ranks the videos by `original_videos`, which `ndx-pose` 0.4.0 deprecates, and by whether the name of the container or of the video holds the other's. It does not read the `source_video` link each container carries, so it would start on the session's first video and offer the others in a menu.
- **The videos:** for a file on DANDI or EMBER, Neurosift drops the leading `../` of a relative `external_file` and looks for the rest below the NWB file's own folder. The links here climb four levels to `sourcedata/rawbids/`, as approved, so neither the videos nor the overlay on them would load from the archive. A local file is another matter. `neurosift view-nwb <file>`, with one `--video <video>` per camera, matches each video by file name.
- **The object list:** it reads the first 200 children of a group and says so when it leaves some out. `processing/behavior` has at most 82 here, now that the side-camera tracks share slots (Request 28).
- **The embargo:** Neurosift takes an EMBER API key in its settings and sends it to `api-dandi.emberarchive.org`.

The requester kept the 3D in `MultiCameraPoseEstimation` and the video links relative, as approved (Request 29). Both are the standard form. `ndx-pose` 0.4.0 defines `MultiCameraPoseEstimation` for 3D triangulated from synchronized cameras, and NWB Inspector asks for relative video paths. Today's Neurosift would give the 3D a pose view only if it were stored a second time in a plain `PoseEstimation`, and would play the videos from the archive only if they sat beside the NWB files.

To look at a converted session before any upload, run `neurosift view-nwb <file>` with one `--video <video>` per camera.
