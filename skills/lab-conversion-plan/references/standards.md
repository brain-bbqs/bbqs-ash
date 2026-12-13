# Standards used by this repository

The pipelines stage raw lab uploads into standardized formats ahead of DANDI upload on the EMBER archive (instance `ember-dandi`, browsable at `https://dandi.emberarchive.org/dandiset/<id>`). Two standards are in use.

Contents: decision guide, NWB targets, BIDS (BEP047) targets, DANDI requirements, expected-output example shapes.

## Decision guide

The choice of standard belongs to the requester. Use this table to understand the implications of their choice, and to shape a recommendation for them to rule on when they left the choice open.

| The data is mostly | Target | Precedent |
| --- | --- | --- |
| Neural recordings (iEEG, EEG, extracellular ephys), with or without behavior | NWB | `labs/inman/`, `labs/suthana/in-lab/` |
| Mixed physiological and behavioral time series (IMU, gaze, analog sensors) | NWB | `labs/inman/` |
| Multicamera video plus pose estimation plus analog/digital sync channels | NWB, raw + processed pair | `labs/shepherd/` |
| Raw behavioral audio, video, or image recordings with no neural data | BIDS `beh` datatype per BEP047 | `labs/kemere/` |
| Behavioral video plus pose files, where the requester wants the videos in BIDS | BIDS study dataset: BEP047 videos in `sourcedata/rawbids/`, pose as one NWB file per session (`ndx-pose`) under `derivatives/pipeline-<name>/`, calibration and model files native beside it | `labs/talmo/` |
| Several animals recorded together in one session (hyperscanning, social groups) | NWB, one file per subject per session, shared videos referenced from each | `labs/zhang/ferret-hyperscanning/` (`labs/sanes/` for the multi-subject-file alternative) |

Both are staging formats on the way to DANDI. Kemere's BIDS tree, for example, is an intermediate step toward NWB. When a dataset straddles the line, lean NWB and note the alternative in the plan so the reviewer decides.

## NWB targets

- Write with `pynwb`. Use a `neuroconv` DataInterface when one exists for the source format (Shepherd uses `DeepLabCutInterface` for DLC pose files). Check for an existing interface before hand-rolling a reader, and check what it actually covers rather than only that it exists: neuroconv's SpikeGadgets interface reads the ephys stream of a `.rec` and skips the digital inputs and headstage sensors the same file holds (Zhang), so those streams still need a reader of their own.
- One `.nwb` file per session by default. Precedented variations: a `_desc-raw` / `_desc-processed` pair per session (Shepherd), one file per subject-walk (Inman), one file per animal when several share a session (Zhang), one multi-subject file per session via `ndx-multisubjects` (Sanes).
- Output layout follows the DANDI convention. Assets sit directly under `sub-<label>/` with the session in the filename. Do not nest a `ses-<label>/` subfolder, dandi validation rejects that form (see the comment in `labs/inman/code/batch_convert.py`).

  ```
  <standardized>/
    sub-<subject>/
      sub-<subject>_ses-<session>_<streams>.nwb
  ```

- A stream suffix like `behavior+ecephys` in the filename describes the modalities inside (Inman precedent).
- Metadata comes from the lab's `code/config.yaml`. The NWB GUIDE (https://nwb-guide.readthedocs.io/en/stable/) documents the field requirements. `labs/inman/code/config.yaml` is the house pattern, including `PROVISIONAL` markers on unconfirmed values.
- Common containers: `TimeSeries` under `acquisition` for raw streams, `ElectricalSeries` with device / electrode-group / electrode-table plumbing for neural channels, `ImageSeries` for video, pose via the `ndx-pose` extension or neuroconv's DLC interface, and `processing/behavior` modules for derived signals.
- Deeper NWB know-how lives in the external `nwb-convert` skill (`.agents/skills/nwb-convert`, installed from `catalystneuro/claude-skills` at the commit pinned in the root `apm.yml`). Install it first (`apm install --frozen`), and consult its knowledge files for interface selection, synchronization, and metadata detail. Where its workflow differs from this repository's layout, the lab skills win (see the external-skills section of `AGENTS.md`).

## BIDS (BEP047) targets

BEP047 covers audio, video, and image recordings of behavior in the `beh` datatype. It is still an open bids-specification pull request, so pin what you follow and note the commit reviewed, as `labs/kemere/prompts/initial.md` does. When the rendered spec is unreachable, read the schema straight from the PR head: `https://raw.githubusercontent.com/bids-standard/bids-specification/refs/pull/2231/head/src/schema/rules/files/raw/beh.yaml`, and `rules/sidecars/beh.yaml` and `media.yaml` beside it.

- Specification: https://github.com/bids-standard/bids-specification/pull/2231
- Reference dataset: `beh_audio_video_recordings` in https://github.com/bids-standard/bids-examples

Load-bearing details, verified at PR head `61fdc19` for Talmo. Re-verify them against the PR's current state on each new use:

- Suffixes and extensions: `_video` (`.mp4`/`.mkv`/`.avi`/`.webm`), `_audiovideo` (same extensions, when an audio stream is present), `_audio` (`.wav`/`.flac`/`.mp3`/`.ogg`/`.aac`/`.m4a`), `_image` (`.png`/`.jpg`/`.tif`/`.tiff`).
- Entity order: `sub`, `ses`, `task`, `acq`, `run`, `recording`, `split`. Subject is required, the rest are optional. `recording-<label>` distinguishes simultaneous camera angles.
- `StartTime` (seconds from the run's time zero) is required in the sidecar of every file that has a `recording` entity. For files of one run listed in `scans.tsv`, `acq_time` minus `StartTime` must be the same moment. So look for per-frame timestamps or per-camera offsets in the source before writing `0`, and say in the sidecar what the value rests on.
- Every media file gets a JSON sidecar with its measured properties (via `ffprobe`: codec, frame rate, frame count, duration, dimensions, pixel format, bit depth). What every file shares and the converter knows up front (camera make and model, `StartTime`, synchronization notes) goes once in a sidecar at the dataset root, such as `video.json`, which reaches every file by the inheritance principle (Talmo). BIDS allows one applicable sidecar per directory level, so a root `<suffix>.json` and a root `desc-<label>_<suffix>.json` must not both match one file.
- Lab-specific raw parameters ride along in the sidecar under a namespaced block (Kemere's `TrackingSettings`), carrying a `Description` and `SourceFile` so provenance is explicit and the block is clearly not part of BIDS itself.
- Dataset scaffolding files are required: `dataset_description.json`, `README`, `participants.tsv`/`.json`, and per-session `scans.tsv`. One `scans.json` and one `sessions.json` at the dataset root describe the columns of every `scans.tsv` and `sessions.tsv` (Talmo). In `scans.tsv`, write each `filename` relative to the directory holding that `scans.tsv`, so `beh/<file>` for a session-level one. The schema calls the format participant-relative, but the validator resolves the path from the file's own directory and rejects a `ses-<label>/` prefix (found by running it on Talmo's output).
- Run the BIDS validator before calling a BIDS conversion done, and keep it running in CI through the lab's `tests/test_bids_validity.py` (see the layout contract). Pass the BEP047 schema as `--schema https://bids-specification--2231.org.readthedocs.build/en/2231/schema.json`, the preview build of the proposal's pull request. Where that host is unreachable, export the schema from the PR head with `bst export --schema <clone>/src/schema --output schema.json` (`pip install bidsschematools`) and pass it as `file://...` or through `BIDS_SCHEMA`. For a study, validate the study root, then each dataset inside it from its own root: the validator's `--recursive` flag only descends into `derivatives/`, so it misses `sourcedata/rawbids/`, and it does not apply a nested dataset's `.bidsignore`. The validator rejects any file it has no rule for once a folder is validated as a dataset, whatever the file is named. So a derivative of NWB or native-format files keeps its `dataset_description.json`, puts its files flat in `sub-*/ses-*/` with no datatype folder, and lists them in a `.bidsignore` at its own root only, as OpenNeuroDerivatives datasets do (Talmo). The raw dataset needs none. The study root gets one too, holding only `dandiset.yaml`. `dandi upload` needs that file there, and `dandi validate` otherwise reports it as not part of BIDS (Chang, Talmo).
- The tree lives at `<standardized>/sourcedata/rawbids/` (Kemere, Talmo). The dandiset root is a `DatasetType: "study"` dataset. Without one, `dandi validate` treats `sourcedata/rawbids/` as a dataset of its own and checks it against the released BIDS schema, which rejects every BEP047 file, so upload gating refuses them (found on Chang's output). Everything that is not the raw BIDS dataset goes in a `DatasetType: "derivative"` dataset under `derivatives/pipeline-<name>/`. A lab-built NWB goes there whole, with only the metadata DANDI needs filled in and its `external_file` paths pointed at the raw videos (Chang), The lab's own documents that describe raw and derived data alike (its README, manifest, quality and subject tables) go in a `docs/` folder at the study root, tables as TSV with `n/a` in empty cells (a blank last column otherwise reads as a missing column, as Talmo's `qc_sessions.csv` did), and a README describing the deposit's own layout headed by a note saying so, and a document about the derived data alone goes in the derivative, at its root when it is the only one (Talmo's pose skeleton). Beside `rawbids/`, `sourcedata/` holds only a table of the individual animals when subjects are groups (Talmo's `mice.tsv`).
- BIDS has no pose standard. Talmo writes each session's pose into one NWB file in the derivative, with `ndx-pose` and every value at the precision of its source file. It keeps calibration and model files byte-for-byte in their native formats under BIDS-style names with a non-schema suffix (`_calibration`), described by one sidecar at the derivative's root rather than one per file. A per-file sidecar that only restates what the file or the raw dataset already holds (shapes, frame rate, source names) is noise, as the Talmo requester judged. Whether pose goes into NWB or stays native is the requester's call.
- When no file belongs to one animal, the subject is a group. A group has no single sex, so leave `sex` out of its `participants.tsv`, which BIDS only recommends, and keep each animal's in a table of the individual animals (Talmo's `mice.tsv`). Kemere uses `sub-multi`. Where animal IDs exist, a subject per unique combination works (Talmo's MouseDyad-10M: the sorted IDs joined, `sub-181313x181321`), with the roster in `participants.tsv` and `sessions.tsv`.
- Task `_events.tsv` and `_events.json` files live beside their related media in `beh/`. The example added by bids-standard/bids-examples PR 523 is pinned at commit `ef0a1be0f314af89c6740622e17f3c94ec3a4b84` for the Chang conversion.
- Multi-animal behavioral recordings need an explicit requester decision about the BIDS subject entity. Chang is a cohort precedent: `sub-cohort<id>` represents the dyad, its BIDS `participants.tsv` carries a comma-separated `participant_ids` link, and individual metadata is retained in a semi-standardized `sourcedata/raw/participants.tsv`. This is an available strategy, not a default for every social recording.

## DANDI requirements that apply either way

- Subject metadata must include species (Latin binomial, or an NCBI taxonomy link such as `http://purl.obolibrary.org/obo/NCBITaxon_9669` for a subspecies, since DANDI's validation rejects trinomials like `Mustela putorius furo`), sex as one of `M`/`F`/`O`/`U`, and age as an ISO 8601 duration (`P30Y`, `P5W3D`) or a date of birth.
- Subject and session labels are alphanumeric. Sanitize anything derived from folder or file names (`sanitize_label` in `labs/inman/code/batch_convert.py`).
- Associated papers become `related_publications` DOI links in NWB session metadata.
- The standardized dandiset needs metadata of its own: a license from the archive's list (EMBER offers CC0 1.0, CC-BY 4.0 and CC-BY-NC-SA 4.0, not MIT), contributors with one `dcite:ContactPerson` carrying an email, funders with their award numbers, and an `about` anatomy term, which DANDI asks for even of behavior-only data (Talmo: UBERON's whole-body term). A draft without a license is `Invalid`. `lab-register` sets it.
- Dandiset ids are six digits. Incoming and standardized may be one shared dandiset or two separate ones. See the field reference in `dispatch/README.md`.

## Expected-output example shapes

BIDS, one session:

```
sourcedata/rawbids/
  dataset_description.json
  README
  participants.tsv
  participants.json
  sub-multi/
    ses-20260710/
      sub-multi_ses-20260710_scans.tsv
      sub-multi_ses-20260710_scans.json
      beh/
        sub-multi_ses-20260710_recording-overhead_video.mp4
        sub-multi_ses-20260710_recording-overhead_video.json
        sub-multi_ses-20260710_acq-average_recording-overhead_image.png
        sub-multi_ses-20260710_acq-average_recording-overhead_image.json
```

NWB, one session, with the internal structure outlined per file (`labs/shepherd/code/README.md` style):

```
sub-<subject>/
  sub-<subject>_ses-<session>_behavior+ecephys.nwb
    session_start_time, session_description, identifier
    general/subject                    species, sex, age, ...
    general/devices                    acquisition hardware
    general/extracellular_ephys        electrode groups + electrode table
    acquisition/
      <one TimeSeries per raw stream>
      <ElectricalSeries for neural channels>
    processing/behavior/
      <derived series>
```
