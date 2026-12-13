# Open questions

The questions this conversion still depends on, and where their answers land. Numbers match the conversion plan in [`prompts/conversion-plan.md`](prompts/conversion-plan.md), so they stay citable from follow-up PRs, commit messages, the `PROVISIONAL` comments in `code/config.yaml` and the descriptions inside the NWB files, whose `general/notes` point here. Q11 to Q14 were added after the plan, Q15 and Q16 with the NWB plan, and Q17 to Q19 while it was built.

The metadata the lab still owes is also tracked in [issue 66](https://github.com/brain-bbqs/bbqs-ash/issues/66).

When a question is answered, quote the answer into `prompts/initial.md` as a new request, make the change, and move the entry to "Resolved" below.

## Status at a glance

| # | Question | Status | Blocks |
| --- | --- | --- | --- |
| [Q6](#q6-camera-timing-in-slap-2m) | Are the SLAP-2M cameras hardware-triggered? | Implemented as assumed, unconfirmed | `StartTime` of SLAP-2M videos |
| [Q8](#q8-three-stray-analysis-files) | What are the three `.slpanalysis.h5` files? | Implemented as proposed, unconfirmed | Three files left out |
| [Q9](#q9-metadata-nobody-supplied) | Timezone, `experimental_code`, acquisition software | Waiting on the lab | Complete acquisition metadata, and the NWB session start |
| [Q10](#q10-2d-track-identity) | Which 2D track is which mouse in MouseDyad-10M? | Assumed in the NWB, waiting on the lab | Per-animal grouping of the MouseDyad-10M 2D |
| [Q11](#q11-triangulation-tool) | Which tool made the 3D? | Waiting on the lab | `GeneratedBy` of the derivative dataset |
| [Q14](#q14-per-animal-metadata) | SLAP-2M sex per session, and CD-1 versus BALB/c among white mice | Placeholders in the output, waiting on the lab | A complete per-animal record |
| [Q15](#q15-mousedyad-10m-calibration-frame) | MouseDyad-10M calibration units, and the transform to the 3D's arena frame | Waiting on the lab | Relating the NWB cameras to the 3D |
| [Q16](#q16-slap-2m-track-correspondence) | Is SLAP-2M track `t` the same animal in every camera and in the 3D? | Assumed in the NWB, unconfirmed | Per-animal grouping of the SLAP-2M NWB |
| [Q17](#q17-scores-of-the-slap-2m-reprojection-files) | How are the scores of the SLAP-2M reprojection files computed? | Waiting on the lab | The `confidence_definition` of the reprojection series |
| [Q18](#q18-side-camera-tracks-in-the-nwb) | One NWB container per SLAP-2M side-camera track, or a few per camera? | Implemented as approved, for the requester to decide | How fast the busiest SLAP-2M files open, and how much of them a viewer lists |
| [Q19](#q19-what-neurosift-shows-of-the-file) | Does Neurosift show the 3D and the linked videos? | Read from its source, for the requester to check and decide | The plan's gate on the batch |
| [Q12](#q12-dandi-upload-not-yet-tried) | DANDI upload behavior | `dandi validate` passes, upload deferred to the first real run | Upload |

## Waiting on the lab or the preprint

### Q9. Metadata nobody supplied

The preprint (Request 10) answered most of this. Authors, funding, ethics approvals, recording labs, camera model and housing now come from it, each cited in `code/config.yaml`.

- **Resolved:** the license. The requester chose CC-BY 4.0, the preprint's license, for the BIDS `License` and the dandisets alike (Request 21). The dataset cards say MIT, which the archive does not offer.
- **Still open:** the timezone of the timestamps. The meaning of `experimental_code` (`ACL2MSFSd/e/m/p`). Which acquisition software (SpinView or campy) recorded which collection.
- **Ask the lab:** those three.
- **Current handling of the timezone:** NWB requires one on the session start. `nwb.timezone` in `code/config.yaml` is `America/New_York`, marked `PROVISIONAL`, and `general/notes` of every NWB file says so. Both collections were recorded at Princeton.

### Q10. 2D track identity

The 3D files name their tracks by animal. The 2D files say `track_0` and `track_1`.

- **Ask the lab:** is 2D `track_0` always the male, as in the 3D?
- **Current handling:** the NWB puts 2D track 0 in the male's container and track 1 in the female's, as the dataset card says, and each such `PoseEstimation` says the order is `PROVISIONAL`. A camera whose file has another number of tracks has none assigned. That is one file of the deposit, camera `21372316` of session `20250904_140306`, with 12 tracks.
- **Where it lands:** `nwb.pose_2d.description` in `code/config.yaml`.

### Q11. Triangulation tool

The preprint says MouseDyad-10M was triangulated from its five cameras and smoothed over time, and that this 3D "was not made with LUC3D". It says SLAP-2M was manually proofread in 3D. It names no triangulation tool for either. It does say both were calibrated in Anipose.

- **Current handling:** the requester named the pipeline after the LUC3D project (Request 14). The derivative is `derivatives/pipeline-luc3d/` and its `GeneratedBy` lists SLEAP and LUC3D, with a description of what was done to the 3D and no tool claim. Anipose is not listed, to avoid suggesting it triangulated the data.
- **Ask the lab:** which tool and version triangulated and smoothed each collection's 3D? This is for completeness and changes no paths.

### Q14. Per-animal metadata

The lab answered most of this on 2026-12-09 (Request 17).

- **MouseDyad-10M, resolved:** dates of birth for all nine animals, so ages are exact per session. All were bred in the lab's colony. The four males are wild-type CD-1. The five females are Esr1-Cre heterozygotes on a CD-1 background that received AAV-flex-taCasp3-TEVp in the PAG to ablate Esr1+ PAG neurons before the recordings.
- **SLAP-2M, resolved:** black mice are C57BL/6J. Agouti mice are most likely the lab's Esr1-flox line, bred in-house, with no Cre cross. The other strains are wild type. Identity stays at cohort level, since the lab cannot recover which animals were in which session.
- **SLAP-2M, placeholders still in the output:**
  - `sex` is `U` for every placeholder mouse in `mice.tsv`. One mouse was female and the rest male. The lab can tell her by eye in the videos but has not listed her sessions. `participants.tsv` has no `sex` column, since a cohort has no single sex.
  - White mice are "CD-1 or BALB/c". Both are albino and the session table does not tell them apart.
  - Ages are ranges in weeks per coat color, from dates of birth the lab called estimates.
  - The agouti strain and genotype carry the lab's "most likely".
- **Ask the lab:** which sessions the female is in, and whether the white mice of a session can be told apart as CD-1 or BALB/c.
- **Where it lands:** `coat_groups` and `mouse_sex` in `code/config.yaml`, and `code/mousedyad10m_subjects.tsv`. Dispatch hashes both, so an edit reprocesses the dataset.

### Q15. MouseDyad-10M calibration frame

Added with the NWB plan ([`prompts/nwb-plan.md`](prompts/nwb-plan.md)). Each session's calibration gives camera translations of about -4.5, 0.6 and -9.3, in units the deposit does not state. The 3D is in metres, translated and rotated into an arena frame, and the transform from the calibration frame is not in the deposit.

- **Checked:** the other cameras' translations run to several hundred. The board file of each calibration gives `square_length = 24` and `marker_length = 18.75` without a unit, and an anipose calibration is in the unit of the board's square length. That points to millimetres, as in SLAP-2M, but the deposit does not say so.
- **Ask the lab:** the unit of the calibration, and the rotation and translation that took the 3D into the arena frame.
- **Current handling:** the NWB stores each camera's calibration as given, and says its extrinsics are in a frame the 3D is not.
- **Where it lands:** `nwb.pose_3d.calibration_note` and `reference_frame` in `code/config.yaml`, which the NWB's camera descriptions and 3D series quote, or the transform itself if the lab supplies it.

### Q16. SLAP-2M track correspondence

Added with the NWB plan. The proofread 2D of each camera and the 3D number their tracks `0` to `n-1`. Nothing in the files says that track `t` is one animal throughout.

- **Checked:** every one of the 444 proofread files has exactly as many tracks and frames as its session's 3D.
- **Ask the lab:** is proofread 2D track `t` in every camera the same mouse as 3D track `t`?
- **Current handling:** the NWB assumes so, since the 3D was triangulated from the proofread 2D, and groups each animal's 3D and 2D by track number. Each such `PoseEstimation` says the correspondence is `PROVISIONAL`.
- **Where it lands:** `nwb.pose_2d.description` in `code/config.yaml`, and the NWB's per-animal containers.

### Q17. Scores of the SLAP-2M reprojection files

Added while the NWB was built. Each camera folder holds a reprojection file of its own, `*.reprojections.slp` with its `.slp.h5` export, beside the session's `reprojections.h5`. Its points repeat `reprojections.h5` to within rounding. It also holds a point score and an instance score for every reprojected point, which nothing in the deposit explains.

- **Checked, on two sessions:** the point score is 0.5 wherever the camera has no proofread 2D point to compare with, which is everywhere for `side` and `sideL`. Otherwise it falls from 1 toward 0 as the reprojection moves away from the proofread 2D point, without following a formula that could be recovered. It is 0 where the file leaves a point out. The tracking score is 0 and the occupancy 1 throughout.
- **Ask the lab:** how the point and instance scores of the reprojection files are computed, and by which rule a reprojected point is left out of them.
- **Current handling:** the scores are stored as they are, the point score as the `confidence` of each reprojection series and the rest in `TrackScores_track<t>_<camera>_reprojection`. Their descriptions say the definition is not documented.
- **Where it lands:** `REPROJECTION_CONFIDENCE` in `code/convert_luc3d_to_bids.py`.

## For the requester

### Q18. Side-camera tracks in the NWB

Added while the NWB was built. The approved plan gives each `side` and `sideL` track its own `PoseEstimation`, since a track there is a fragment and not an animal (Request 25). The side-camera model leaves far more tracks than the plan had counted.

- **Measured, on all 148 side-camera files:** 16,898 tracks in total. A file has 67 at the median and up to 690, and half of its tracks are 12 frames or shorter. In every file the largest number of tracks alive at once, counting a track from its first to its last frame, is the session's number of animals.
- **What that costs, in the busiest session, `10072022145420`, with 1,346 side tracks:** the NWB holds 24,002 groups and 91,603 datasets. It is 371 MB, of which 88 MB is HDF5 overhead. `pynwb` takes 130 s to open it, `pynwb` validation 193 s and NWB Inspector 313 s. A remote reader must fetch 124 MB to list it. NWB Inspector's orientation check flags every track of one or two frames, 3,120 warnings, none an error. A session with 40 side tracks opens in 5 s and lists in 10 MB. A MouseDyad-10M session, with no side cameras, opens in 1 s and lists in 2 MB.
- **What a viewer lists:** Neurosift's object list reads the first 200 children of a group and says that only a subset is shown (Q19). `processing/behavior` has 2 + 16 n + 2 S children, for n animals and S side tracks. That is more than 200 in 46 of the 74 sessions, 330 at the median and up to 2,758. By name the side-camera containers come before `Skeletons` and every `TrackScores_*`. In the two busier sessions converted, the list would hold the animals' containers and about 190 of the `sideL` tracks, and leave out the other `sideL` tracks, every `side` track and every score series, the animals' among them. To find the videos, its pose view also visits every group under `acquisition` and `processing`, nearly all of the busiest session's 24,002.
- **Nothing fails.** All five real sessions tried pass `pynwb` validation and `dandi validate`.
- **The alternative:** as many containers per side camera as the session has animals, instead of one per track. A track takes the first free container at its first frame and keeps it to its last, so the tracks of a container follow one another, and a column beside the scores says which track holds each frame. Every point, score and track number stays. The deposit would hold 252 side-camera containers instead of 16,898, at most eight in a session, and `processing/behavior` at most 82 children. A track would then be a stretch of a series and not a container of its own, and a container would not be an animal.
- **Current handling:** as approved, one `PoseEstimation_<camera>_track<k>` per track.
- **Where it lands:** `add_loose_tracks` in `code/convert_luc3d_to_bids.py`, the mapping in [`prompts/nwb-plan.md`](prompts/nwb-plan.md) and the fixtures. The 12-track camera of MouseDyad-10M session `20250904_140306` (Q10) is stored the same way and would follow the same rule.

### Q19. What Neurosift shows of the file

Added while the NWB was built. The plan gates the batch on opening one converted session in Neurosift, and asks that the choice come back to the requester if its pose view misses the `MultiCameraPoseEstimation` containers. `neurosift.app` cannot be reached from the build sandbox, so no file was opened there. What follows was read from Neurosift's source, the `main` branch of `flatironinstitute/neurosift` on 2026-12-13, and from applying its rules to the five converted real sessions. The viewer changes often, so the requester's own look decides.

- **The 3D:** the pose view, "Pose overlay", takes a `PoseEstimation` that holds `PoseEstimationSeries`. `MultiCameraPoseEstimation` does not inherit from `PoseEstimation`, so it gets no pose view. Its 3D series open one at a time, as x, y and z traces over time. The "XY" view of a `SpatialSeries` takes two columns only.
- **The 2D:** every per-camera `PoseEstimation` matches the pose view, whether it sits inside an animal's container or beside it. The view takes its time base from `starting_time` and `rate`, which is how every series here is timed. It ranks the videos by `original_videos`, which `ndx-pose` 0.4.0 deprecates, and by whether the name of the container or of the video holds the other's. It does not read the `source_video` link each container carries, so it would start on the session's first video and offer the others in a menu.
- **The videos:** for a file on DANDI or EMBER, Neurosift drops the leading `../` of a relative `external_file` and looks for the rest below the NWB file's own folder. The links here climb four levels to `sourcedata/rawbids/`, as approved, so neither the videos nor the overlay on them would load from the archive. A local file is another matter. `neurosift view-nwb <file>`, with one `--video <video>` per camera, matches each video by file name.
- **The object list:** it reads the first 200 children of a group (Q18).
- **The embargo:** Neurosift takes an EMBER API key in its settings and sends it to `api-dandi.emberarchive.org`.
- **For the requester:** whether the 3D stays in `MultiCameraPoseEstimation` and the video links stay relative, both as approved. Both are the standard form. `ndx-pose` 0.4.0 defines `MultiCameraPoseEstimation` for 3D triangulated from synchronized cameras, and NWB Inspector asks for relative video paths. Today's Neurosift would give the 3D a pose view only if it were stored a second time in a plain `PoseEstimation`, and would play the videos from the archive only if they sat beside the NWB files. The other way is to raise both with Neurosift.
- **Current handling:** as approved.
- **Where it lands:** `write_dyad_nwb`, `write_slap_nwb` and `add_camera` in `code/convert_luc3d_to_bids.py`.

## Implemented, unconfirmed

### Q6. Camera timing in SLAP-2M

BEP047 requires `StartTime` on every file with a `recording` entity. The requester assumes all cameras share one time stream. The MouseDyad-10M card says "hardware-synchronized". The SLAP-2M card says only "synchronized".

- **Checked:** no file in the deposit holds per-frame timestamps or per-camera offsets. Video timestamps are evenly spaced in both collections. SLAP-2M cameras of a session have identical frame counts. The per-camera timestamps in SLAP-2M file names differ by 6 to 18 s within a session, which reads as file creation order.
- **Current handling:** `StartTime: 0` everywhere, with the source timestamp kept in each sidecar's `Synchronization` block.
- **Ask the lab:** were the SLAP-2M cameras hardware-triggered, so that frame N is simultaneous across cameras?

### Q8. Three stray analysis files

SLAP-2M sessions `10212022175626` (top, topL) and `10212022181154` (back) each hold a `*.predictions.proofread.slpanalysis.h5` beside the regular `*.predictions.proofread.slp.analysis.h5`.

- **Current handling:** reported in the run summary and not converted.

## Deferred

### Q12. DANDI upload not yet tried

The BIDS validator has been run (Request 8, results in [`code/README.md`](code/README.md)). The study root, `sourcedata/rawbids/` and the derivative each validate without errors from their own roots. The derivative relies on the `.bidsignore` at its root.

- `dandi validate` (0.85.0) was run on 2026-12-13 on both studies as converted from five real sessions, each with a `dandiset.yaml` at its root. It reports no errors: the BIDS part passes and the NWB files are inspected. The study root's `.bidsignore` lists `dandiset.yaml`, which `dandi validate` otherwise reports as not part of BIDS.
- The upload itself could not be tried from the build sandbox. Both projects are registered with the default `upload_validation`, so a refused upload fails the run visibly. Switching to `ignore` is the requester's call.
- Opening a converted session in Neurosift, which the NWB plan gates the batch on, is also still to do. Q19 holds what its source says to expect.

## Resolved

| # | Question | Answer | Where |
| --- | --- | --- | --- |
| Q1 | Where the raw BIDS dataset sits | `sourcedata/rawbids/`. The lab's documents sit in the study's `docs/`, and the pose skeleton at the root of `derivatives/pipeline-luc3d/`. | Request 15 |
| Q2 | Subject model | One subject per unique pair of animal IDs in MouseDyad-10M. One subject per combination of coat-color counts in SLAP-2M, `sub-cohortW<n>A<n>B<n>`. | Requests 2 and 15 |
| Q3 | Pose format | Native `.slp` and others for now. NWB later. | Request 2 |
| Q4 | One derivative dataset or several | One, `derivatives/pipeline-luc3d/` | Request 4 |
| Q5 | Models | Kept, in `derivatives/pipeline-luc3d/models/` | Requests 2 and 4 |
| Q7 | Lab key | `talmo` | Request 2 |
| Q13 | Derivative dataset names and where the models sit | Everything under `derivatives/pipeline-luc3d/` | Request 4 |
| Q12 (part) | Should session `20250904_183921` be converted? | No. The lab excluded it from the paper and the release. | Request 6 |
