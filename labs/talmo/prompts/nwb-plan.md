# Talmo lab NWB plan (LUC3D pose derivatives of MouseDyad-10M and SLAP-2M)

Status: approved by the requester on 2026-12-12 (Request 26 of [the request record](initial.md)), with the decisions of Requests 24 and 25. The request is Request 23. Its questions for the lab, Q15 and Q16, are tracked in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md).

The goal is a file that viewers such as Neurosift can show (Request 25): every stream a standard type where one exists, every object described, and arrays a remote reader can fetch a window of. It follows the BIDS conversion of [`conversion-plan.md`](conversion-plan.md), whose videos, identities and tables it reuses unchanged.

## Questions for review

Each has a default. Say which to change.

1. **NWB replaces the native pose files, or sits beside them.** You asked to consolidate the many derivative files. Default: one NWB per session replaces the copied 2D and 3D pose files in `derivatives/pipeline-luc3d/`. The calibration TOMLs, the board and detection files, the models and the skeleton stay as they are. Every native file also stays in the incoming dandiset `000641`. Every value the replaced files hold goes into the NWB at its source precision, float64, and nothing is left out to be recomputed (Request 24). The replaced paths become the projects' `retired` globs (brain-bbqs/bbqs-ash#86), so dispatch deletes them once the NWB is up. The pose files now take 69 GB in `000643` and 73 GB in `000642`, much of it the same points twice, once in `.slp` and once in `.h5`. The NWB holds each once and would take about 45 GB and 22 GB before compression. SLEAP's own `.h5` files are gzip-compressed to under half their size, and the NWB can be too. The alternative keeps both, at the cost of the duplicate.
2. **One NWB per session.** Default: one file per session, whose NWB subject is the BIDS subject, a pair or a cohort. It holds every camera, the calibration and every animal once. The alternative for MouseDyad-10M is one file per animal per session. That gives each file a real sex and age, but splits the 2D by a track order the files do not confirm (Q10) and duplicates the cameras. SLAP-2M has no animal IDs, so it can only be per session.
3. **The group as NWB subject.** Default: a standard `Subject` with the BIDS label, sex `U` for a pair and `O` for a cohort (as Request 18 chose), the animals' age range, and the roster in its description. This follows Chang. It does not use the `ndx-multisubjects` file type, which replaces `Subject` and makes DANDI report `check_subject_exists` as CRITICAL on every file (Sanes).
4. **SLAP-2M side cameras.** Decided in Request 25: they go in, beside the animals' containers rather than in them, since a track there is a fragment, not an animal. Decided in Request 28: the tracks of a camera share as many `PoseEstimation` containers as it ever has tracks alive at once, called slots here, and a column beside each slot's scores gives the track that holds each frame. The side cameras of the deposit hold 16,898 tracks, too many for a container each. Each description says the tracks come from a separate bottom-up model, are not proofread, and are not used by the 3D.
5. **SLAP-2M products that could be recomputed.** Decided in Request 24: nothing is recomputed, so all go in. The arena-aligned 3D, the camera-frame 3D, the reprojections into all eight cameras, and the 24 arena landmarks as a table.
6. **SLEAP scores beyond the per-point score.** Each point's score becomes the series `confidence`. `ndx-pose` has no field for SLEAP's instance scores, tracking scores or track occupancy. Default, by the rule of Request 24: one `TimeSeries` per animal and camera holds all three, beside the pose.
7. **File name.** Default: `sub-<subject>_ses-<session>_behavior+image.nwb` in the derivative's session folder, as Chang names its NWB. `+image` marks the external videos it links. The derivative's `.bidsignore` gains `*.nwb`.
8. **Timezone.** NWB requires a timezone on the session start, which the deposit does not give (Q9). Default: `America/New_York`, where both collections were recorded, marked `PROVISIONAL`.

New questions for the lab, now in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md):

- **Q15. MouseDyad-10M calibration frame.** Its calibration translations are in units the deposit does not state (about -4.5, 0.6, -9.3). Its 3D is in metres in an arena frame, and the transform from the calibration frame is not in the deposit. Until the lab supplies both, the NWB says the cameras' extrinsics are in an unrelated frame.
- **Q16. SLAP-2M track correspondence.** The proofread 2D of each camera and the 3D both number their tracks `0` to `n-1`. Default: track `t` is the same animal in every camera and in the 3D, since the 3D was triangulated from the proofread 2D. Ask the lab to confirm.

## Standard and granularity

NWB 2.11, as written by `pynwb` 4.2.0, with `ndx-pose` 0.4.0, the versions that resolve today. That version adds the two types this needs:

- `CalibratedCamera`, a `Device` with its intrinsic matrix, rotation, translation and distortion.
- `MultiCameraPoseEstimation`, which holds 3D keypoints and one 2D `PoseEstimation` per camera.

One `MultiCameraPoseEstimation` per animal keeps each animal's 3D and its 2D in every camera together. The pin is `ndx-pose>=0.4`.

The NWB is written by the existing converter, in the same pass that writes the BIDS study. It is not a separate pipeline. Dispatch's projects and sessions rules stay as they are. Its `outputs` rule for both projects names the session's NWB file, so that a session published before the NWB does not count as converted (Request 30).

## Identity rules

| Thing | Rule |
| --- | --- |
| Subject and session | The BIDS labels, unchanged: `181313x181321`, `cohortW1A1B1`, `20250827141755` |
| NWB `identifier` | A UUID5 of the dataset key and session label, so a rerun writes the same identifier |
| Animal container | `MultiCameraPoseEstimation_<animal>`. MouseDyad-10M: the animal ID from the 3D track name (`181321` from `181321_0`). SLAP-2M: `track<t>` |
| Camera | `camera_<label>` device and `video_<label>` series, the label being the BIDS `recording` entity (`21241563`, `back`) |
| Per-camera 2D | `PoseEstimation_<label>` inside its animal's container. MouseDyad-10M 2D track `t` is the animal of sex `track_sexes[t]` (Q10). SLAP-2M 2D track `t` is 3D track `t` (Q16) |
| Reprojection (SLAP-2M) | `PoseEstimation_<label>_reprojection` inside its animal's container |
| Camera-frame 3D (SLAP-2M) | `MultiCameraPoseEstimation_track<t>_calibrationframe`, holding only 3D series |
| SLEAP scores | `TrackScores_<animal>_<label>`, a `TimeSeries` in `processing/behavior` |
| Side-camera tracks (SLAP-2M) | `PoseEstimation_<side or sideL>_slot<i>` in `processing/behavior`, with `TrackScores_slot<i>_<side or sideL>`, whose last column is the track number |
| Body part | A `PoseEstimationSeries` named as the skeleton node (`Nose`, `Ear_R`, ...) |

## Mapping, MouseDyad-10M

Per session. Source names are the lab's.

| Source | Today in the derivative | In the NWB |
| --- | --- | --- |
| `<serial>/<serial>-<ts>.analysis.h5`, `tracks` (2, 2, 15, frames) and `point_scores` (2, 15, frames) | `..._recording-<serial>_desc-predictions_pose.h5` | Per track, `PoseEstimation_<serial>` in that animal's container: per node, `data` = x and y in pixels, `confidence` = the point score. Retired |
| `<serial>/<serial>-<ts>.slp` | `..._recording-<serial>_desc-predictions_pose.slp` | Not read. It holds the same predictions as the `.analysis.h5`. Retired |
| `instance_scores`, `tracking_scores`, `track_occupancy` | in the `.h5` above | Per track, `TrackScores_<animal>_<serial>`, a `TimeSeries` of three columns at the session's rate (question 6) |
| `<ts>_points3d_translated_rotated_metric.h5`, `tracks` (frames, 2, 15, 3) in metres | `..._desc-arena_pose.h5` | Per track, the 3D series of `MultiCameraPoseEstimation_<animal>`, `unit` "meters". `recording_frame_rate` is the rate of every series. Retired |
| its `experimental_code` | `sessions.tsv` | `general/notes` and the session description |
| `calibration/*_calibration.toml`, one `[cam_N]` per camera | `..._calibration.toml` | `CalibratedCamera` `camera_<serial>`: `matrix` → intrinsic matrix, `distortions` → distortion coefficients, `rotation` (Rodrigues) → rotation matrix, `translation` → translation vector (Q15). The TOML stays too |
| `calibration/*_cboard.toml`, `*_calibration.metadata.h5` | `desc-board`, `desc-detections` | Stay as they are. No NWB type fits |
| `<serial>/<serial>-<ts>.mp4` | `sourcedata/rawbids/.../beh/..._recording-<serial>_video.mp4` | `acquisition/video_<serial>`, an external `ImageSeries` linking the BEP047 video by relative path, with its frame count and rate |
| `mouse_skeleton.toml` | the derivative's root | `Skeletons/mouse`. The file stays too |
| `models/**` | `models/` | Stay as they are. The `scorer` names them |

## Mapping, SLAP-2M

Per session.

| Source | Today in the derivative | In the NWB |
| --- | --- | --- |
| `<cam>/*.predictions.proofread.slp.analysis.h5` (back, backL, mid, midL, top, topL), `tracks` (n, 2, 15, frames) | `..._recording-<cam>_desc-proofread_pose.h5` | Per track `t`, `PoseEstimation_<cam>` in `MultiCameraPoseEstimation_track<t>`. Retired |
| `<cam>/*.predictions.proofread.slp` | `desc-proofread_pose.slp` | Not read. Same points. Retired |
| the proofread `.h5`'s `instance_scores`, `tracking_scores`, `track_occupancy` | in that `.h5` | Per track, `TrackScores_track<t>_<cam>` (question 6) |
| `side`, `sideL` `*.mp4.predictions.slp`, read with `sleap-io` (the only file for these cameras) | `desc-predictions_pose.slp` | Per slot `i`, `PoseEstimation_<cam>_slot<i>` linking `camera_<cam>` and `video_<cam>`, its series spanning the video. A track takes the lowest slot that is free at its first frame and keeps it to its last. The instance score, the tracking score and the track number as `TrackScores_slot<i>_<cam>`. `scorer` names the side model, `source_software` sleap-nn 0.2.0. Retired (question 4) |
| `reprojections.h5`, one array (frames, n, 15, 2) per camera, all eight | `desc-reprojections_pose.h5` | Per track and camera, `PoseEstimation_<cam>_reprojection` in that animal's container, in pixels. Retired |
| `<cam>/*.reprojections.slp` and `.slp.h5` | `..._recording-<cam>_desc-reprojections_pose.*` | Not read, if they prove to hold the same points as `reprojections.h5` (checked at scaffolding). Their scores, if any, as for the proofread 2D. Retired |
| `aligned_points3d.h5`, `tracks` (frames, n, 15, 3) in mm | `desc-arena_pose.h5` | Per track, the 3D series of `MultiCameraPoseEstimation_track<t>`, `unit` "millimeters". Retired |
| `points3d.h5` (camera frame) | `desc-camera_pose.h5` | Per track, the 3D series of `MultiCameraPoseEstimation_track<t>_calibrationframe`, in mm, in the frame the `CalibratedCamera` extrinsics use. Retired |
| `aligned_cage_points3d.h5`, `tracks` (1, 1, 24, 3) | `desc-arenalandmarks_pose.h5` | `ArenaLandmarks`, a table of 24 rows with `x`, `y`, `z` in mm. The lab names no landmark, so rows are numbered. Retired |
| `calibration.toml`, 8 cameras, translations in mm | `..._calibration.toml` | `CalibratedCamera` per camera, in the camera frame of `points3d.h5`. The TOML stays too |
| `alignment.toml` | `desc-arena_calibration.toml` | Stays as it is. The 3D series' `reference_frame` names it |
| videos, skeleton, models | as above | as in MouseDyad-10M |

## Expected output, one MouseDyad-10M session

```
derivatives/pipeline-luc3d/
  dataset_description.json  README  .bidsignore (+ *.nwb)
  mouse_skeleton.toml  models/  calibration.json
  sub-181313x181321/ses-20250827141755/
    sub-181313x181321_ses-20250827141755_behavior+image.nwb
    sub-181313x181321_ses-20250827141755_calibration.toml
    sub-181313x181321_ses-20250827141755_desc-board_calibration.toml
    sub-181313x181321_ses-20250827141755_desc-detections_calibration.h5
```

```
NWBFile  identifier=<uuid5>  session_id="20250827141755"
  session_start_time  2025-08-27T14:18:04-04:00   (timezone PROVISIONAL, question 8)
  session_description, experiment_description, keywords
  experimenter ["Mimica, Bartul"]  institution "Princeton University"  lab "Murthy lab"
  related_publications ["doi:10.64898/2026.11.17.767188"]
  general/subject  Subject
    subject_id "181313x181321"  species "Mus musculus"  sex "U"  age "P122D/P141D"
    strain "CD-1"  description "Male 181321 (wild type) and female 181313 (Esr1-Cre, PAG ablation) ..."
  general/device_models
    Blackfly S   DeviceModel  manufacturer "FLIR"
  general/devices
    camera_21241563 ... camera_22085397   CalibratedCamera
      model -> Blackfly S, intrinsic_matrix (3, 3), rotation_matrix (3, 3),
      translation_vector (3,), distortion_coefficients (5,)
  acquisition
    video_21241563 ... video_22085397   ImageSeries, format "external"
      external_file ["../../../../sourcedata/rawbids/sub-181313x181321/ses-20250827141755/beh/
                      sub-181313x181321_ses-20250827141755_recording-21241563_video.mp4"]
      starting_frame [0]  num_samples 180200  rate 150.105  device -> camera_21241563
  processing/behavior
    Skeletons/mouse   Skeleton  nodes (15)  edges (14, 2)
    MultiCameraPoseEstimation_181321   the male, 3D track 181321_0, 2D track 0
      skeleton -> mouse  source_software "LUC3D"  description
      Nose ... Neck   PoseEstimationSeries  data (180199, 3) float64 "meters"
                      reference_frame "arena frame, z up, floor at z = 0 ... (Q15)"  rate 150.105  starting_time 0
      PoseEstimation_21241563 ... PoseEstimation_22085397
        device -> camera_<serial>  source_video -> video_<serial>  skeleton -> mouse
        source_software "SLEAP" 1.3.3  scorer "250505_195550 centroid and centered-instance models"
        Nose ... Neck   PoseEstimationSeries  data (180200, 2) float64 "pixels"
                        confidence (180200,) float64  confidence_definition "SLEAP point score"
                        reference_frame "(0, 0) is the top-left corner of the video frame"  rate 150.105
    MultiCameraPoseEstimation_181313   the female, as above
    TrackScores_181321_21241563 ... TrackScores_181313_22085397   TimeSeries
      data (180200, 3) float64, columns instance score, tracking score, occupancy  rate 150.105
```

A SLAP-2M file has the same shape, with eight cameras, `MultiCameraPoseEstimation_track0` to `track<n-1>`, and millimetres. Each animal's container holds six `PoseEstimation_<cam>` (not side or sideL) and eight `PoseEstimation_<cam>_reprojection`. Beside it sit `MultiCameraPoseEstimation_track<t>_calibrationframe`, the `TrackScores`, and the `PoseEstimation_<side or sideL>_slot<i>` containers, as many per side camera as it has tracks alive at once. `ArenaLandmarks` is a table in `processing/behavior`. Its subject is `cohortW1A1B1`, sex `O`, age `P6W/P16W` from the session's `age_range`, which spans its white, agouti and black mice.

At float64, a MouseDyad-10M session's pose is about 800 MB before compression, and a SLAP-2M session with three mice about 260 MB.

## Metadata plan

New keys under each dataset of `code/config.yaml`. Editing that file reconverts every session, which this change needs anyway.

| Key | MouseDyad-10M | SLAP-2M | Source |
| --- | --- | --- | --- |
| `timezone` | `America/New_York` PROVISIONAL | the same | question 8, Q9 |
| `experimenter` | `Mimica, Bartul` | `Oline, Stefan N.` | preprint author contributions |
| `lab` | `Murthy lab` | `Falkner lab` | `institution` in `config.yaml` |
| `keywords` | 3D pose estimation, multi-animal tracking, social behavior, SLEAP, mouse | the same | proposed here, from the preprint's title and abstract |
| `pose_2d` scorer and software | SLEAP 1.3.3, models `250505_195550` | SLEAP, manually proofread, version not recorded | the `.slp` provenance |
| `pose_3d` software and frame | LUC3D, arena frame in metres (Q11, Q15) | LUC3D, arena frame through `alignment.toml`, millimetres | `generated_by`, the files |

`related_publications`, `institution`, species, strains, genotypes, sexes and ages come from what the BIDS conversion already holds: `references` in `config.yaml`, `participants.tsv`, `sessions.tsv` and `mice.tsv`.

## Implementation checks carried into scaffolding

- A synthetic file with this layout writes and reads back with `pynwb` 4.2.0 and `ndx-pose` 0.4.0, including a reprojection `PoseEstimation` beside each camera's, a 3D-only `MultiCameraPoseEstimation` and the `TrackScores` series. `pynwb` validation finds nothing. NWB Inspector, under its DANDI configuration, flags only placeholder series descriptions, missing keywords and experiment description, all filled by the metadata plan, and the synthetic video path, which does not exist.
- `pynwb` 4.2 refuses an external `ImageSeries` timed by `rate` without `num_samples`. Take it from the video's `VideoFrameCount`.
- `pynwb` 4.2 deprecates `manufacturer` on a `Device`. The cameras link one `DeviceModel` instead, which a `CalibratedCamera` accepts without warning.
- Every value keeps the sources' float64 (Request 24). The schema names float32, which HDMF reads as a minimum: a synthetic file with float64 pose, confidence and calibration keeps float64 on read-back and passes `pynwb` validation. Missing points stay NaN.
- SLEAP point scores are meant to lie in 0 to 1 but can exceed 1. Check the real range and say so in `confidence_definition` rather than rescale.
- The rotation is a Rodrigues vector in the TOML and a matrix in `CalibratedCamera`. Convert with NumPy, without OpenCV.
- The 3D is up to 11 frames shorter than the 2D. Every series starts at 0 at the session's rate, aligned by frame index, as in the BIDS sidecars.
- The relative video path climbs four levels to the study root. Check that `dandi validate` resolves it inside a BIDS study, as Chang's NWB does.
- NWB writes random object IDs, so the golden test cannot compare bytes. Either derive object IDs from the identifier, as Chang does, or compare an outline of each NWB read back.
- Retired globs per project, with the root sidecars of the retired kinds. `dispatch/tests/test_sessions.py` checks them against the expected output.
- Run `dandi validate` on one converted real session before the first upload.
- Open that session in Neurosift before converting the rest, and check that it shows each animal's 3D and per-camera 2D, the side-camera tracks, the scores, the landmarks and the linked videos. `MultiCameraPoseEstimation` is new in `ndx-pose` 0.4.0, and whether Neurosift has a view for it could not be checked from the build sandbox. Its series are standard `SpatialSeries`, which a viewer can plot either way. If its pose view misses them, bring the choice back to the requester. The dandisets are embargoed on EMBER, so check too how a viewer reaches them.
- Chunk every series along time and gzip it, so a remote reader fetches a window of the recording, not the whole file.
- Give every series and container a real description, which is what a viewer shows. NWB Inspector flags placeholders.
- `sleap-io` joins the environment, for the side-camera `.slp` files.

## Amendments at implementation

What the build found or added, against the text above. Where a later request decided an item, the text above says what was decided.

- **Approved by Request 30. The `outputs` rule of both projects names the NWB file**, not `scans.tsv`. "Standard and granularity" first said the rules would stay as they were. A runner without a manifest rebuilds one from the archive's listing and counts a session matching the rule as converted by the current code. Sessions published before the NWB have a `scans.tsv` too, so they would never get an NWB there. `retired` and the registered commands are as planned.
- **Changed by Request 28, formerly Q18. The side cameras hold far more tracks than this plan counted**: 16,898 over 148 files, 67 per file at the median and up to 690. One `PoseEstimation` per track, as first approved, passed every check, but the busiest file took `pynwb` 130 s to open, and Neurosift's object list would have stopped at the first 200 children of `processing/behavior` in 46 of the 74 sessions. No file holds more tracks alive at once than its session has animals. The tracks now share slots, as decision 4 and the tables above say, 252 containers in the deposit.
- **Decided by Request 29, formerly Q19. What Neurosift shows**, read from its source on 2026-12-13, since it cannot be reached from the build sandbox. Its pose view takes each per-camera `PoseEstimation` and not `MultiCameraPoseEstimation`, whose 3D series open one at a time as traces. For a file on the archive it does not follow the relative video path that climbs to the study root. The check above says to bring the choice back to the requester if the pose view misses the 3D. The requester kept both as approved.
- **A camera whose 2D file does not have one track per animal has no track assigned to an animal.** Its tracks go beside the animals' containers in slots, `PoseEstimation_<label>_slot<i>`, as the side-camera tracks do. One file of the deposit is like that, the 12-track camera of MouseDyad-10M session `20250904_140306`, whose tracks fit two slots. The identity rules above cover only files with one track per animal.
- **The reprojection files do hold scores**, so they went in as the SLAP-2M table says: the point score as the `confidence` of each reprojection series, and the rest as `TrackScores_track<t>_<label>_reprojection`. Their points repeat `reprojections.h5` to within 1.2e-13 pixels and leave a few out, so the points come from `reprojections.h5`, and a difference above 1e-6 pixels is reported per session. How the scores are computed is Q17.
- **Side-camera `TrackScores` have two columns**, instance score and tracking score, as the SLAP-2M table says. The `.slp` holds no occupancy, and none is derived.
- **2D `reference_frame`**: (0, 0) is the centre of the top-left pixel, not its corner. SLEAP has stored points that way since format 1.1, and every file of the deposit is at 1.1 or later.
- **Storage.** A series of 1,024 frames or more is chunked along time (16,384 frames) and gzipped. A shorter one is one contiguous block, since HDF5's chunk index would cost more than compression saves on it. The big arrays are written last and HDF5's metadata in 1 MiB blocks, so that a remote reader can list a file from its first megabytes.
- **`sleap-io`'s whole-file array is float32.** The side-camera files are read instance by instance instead, which keeps their float64.
- **The study root gains a `.bidsignore` listing `dandiset.yaml`**, as Chang's has. Without it `dandi validate` reports the file `dandi upload` needs there as not part of BIDS.
- **`general/notes`** of every file holds the session's `experimental_code` and known issue, the timezone caveat, and a pointer to the open questions, since the descriptions cite them by number.
- **Sizes.** A real MouseDyad-10M session's NWB is 335 MB, against 430 MB of analysis and 3D files and 838 MB of `.slp` files it replaces. SLAP-2M files of 2, 3 and 4 mice are 75, 191 and 269 MB.
