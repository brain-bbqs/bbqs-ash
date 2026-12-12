# Open questions

The questions this conversion still depends on, and where their answers land. Numbers match the conversion plan in [`prompts/conversion-plan.md`](prompts/conversion-plan.md), so they stay citable from follow-up PRs, commit messages and the `PROVISIONAL` comments in `code/config.yaml`. Q11 to Q14 were added after the plan.

The metadata the lab still owes is also tracked in [issue 66](https://github.com/brain-bbqs/bbqs-ash/issues/66).

When a question is answered, quote the answer into `prompts/initial.md` as a new request, make the change, and move the entry to "Resolved" below.

## Status at a glance

| # | Question | Status | Blocks |
| --- | --- | --- | --- |
| [Q6](#q6-camera-timing-in-slap-2m) | Are the SLAP-2M cameras hardware-triggered? | Implemented as assumed, unconfirmed | `StartTime` of SLAP-2M videos |
| [Q8](#q8-three-stray-analysis-files) | What are the three `.slpanalysis.h5` files? | Implemented as proposed, unconfirmed | Three files left out |
| [Q9](#q9-metadata-nobody-supplied) | Timezone, `experimental_code`, acquisition software | Waiting on the lab | Complete acquisition metadata |
| [Q10](#q10-2d-track-identity) | Which 2D track is which mouse in MouseDyad-10M? | Waiting on the lab | Per-animal use of the 2D files |
| [Q11](#q11-triangulation-tool) | Which tool made the 3D? | Waiting on the lab | `GeneratedBy` of the derivative dataset |
| [Q14](#q14-per-animal-metadata) | SLAP-2M sex per session, and CD-1 versus BALB/c among white mice | Placeholders in the output, waiting on the lab | A complete per-animal record |
| [Q15](#q15-mousedyad-10m-calibration-frame) | MouseDyad-10M calibration units, and the transform to the 3D's arena frame | Waiting on the lab | Relating the NWB cameras to the 3D |
| [Q16](#q16-slap-2m-track-correspondence) | Is SLAP-2M track `t` the same animal in every camera and in the 3D? | Assumed in the NWB plan, unconfirmed | Per-animal grouping of the SLAP-2M NWB |
| [Q12](#q12-dandi-upload-not-yet-tried) | DANDI upload behavior | Deferred to the first real run | Upload |

## Waiting on the lab or the preprint

### Q9. Metadata nobody supplied

The preprint (Request 10) answered most of this. Authors, funding, ethics approvals, recording labs, camera model and housing now come from it, each cited in `code/config.yaml`.

- **Resolved:** the license. The requester chose CC-BY 4.0, the preprint's license, for the BIDS `License` and the dandisets alike (Request 21). The dataset cards say MIT, which the archive does not offer.
- **Still open:** the timezone of the timestamps. The meaning of `experimental_code` (`ACL2MSFSd/e/m/p`). Which acquisition software (SpinView or campy) recorded which collection.
- **Ask the lab:** those three.

### Q10. 2D track identity

The 3D files name their tracks by animal. The 2D files say `track_0` and `track_1`.

- **Ask the lab:** is 2D `track_0` always the male, as in the 3D?
- **Current handling:** the derivative's `desc-predictions_pose.json` states that the order is unconfirmed.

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

- **Ask the lab:** the unit of the calibration, and the rotation and translation that took the 3D into the arena frame.
- **Current handling:** the NWB stores each camera's calibration as given, and says its extrinsics are in a frame the 3D is not.
- **Where it lands:** the NWB's camera descriptions and the 3D series' `reference_frame`, or the transform itself if the lab supplies it.

### Q16. SLAP-2M track correspondence

Added with the NWB plan. The proofread 2D of each camera and the 3D number their tracks `0` to `n-1`. Nothing in the files says that track `t` is one animal throughout.

- **Ask the lab:** is proofread 2D track `t` in every camera the same mouse as 3D track `t`?
- **Current handling:** the NWB plan assumes so, since the 3D was triangulated from the proofread 2D, and groups each animal's 3D and 2D by track number.
- **Where it lands:** the NWB's per-animal containers.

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

- Whether `dandi upload` accepts a study dataset with these derivatives is unknown. Both projects are registered with the default `upload_validation`, so a refused upload fails the run visibly. Switching to `ignore` is the requester's call.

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
