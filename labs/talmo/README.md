# talmo-U01DA063581-ingest

Data ingest codebase for the Talmo lab, nested under `labs/talmo/` in the [bbqs-ash](https://github.com/brain-bbqs/bbqs-ash) repo (see the [top-level README](../../README.md) for how labs are organized).

It converts the two LUC3D collections of dandiset `000641` into BIDS study datasets. Videos become a raw BIDS dataset following [BEP047](https://github.com/bids-standard/bids-specification/pull/2231). Each session's SLEAP 2D pose, triangulated 3D pose, reprojections and scores go into one [NWB](https://www.nwb.org) file under `derivatives/pipeline-luc3d/`, written with [`ndx-pose`](https://github.com/rly/ndx-pose). The camera calibration files and the models stay beside it in their native formats.

| Dataset key | Collection | Incoming | Standardized |
| --- | --- | --- | --- |
| `mouse-dyad-10m` | MouseDyad-10M, male-female mouse pairs, 5 cameras, 55 sessions (a 56th is excluded) | `000641` | `000643` |
| `slap-2m` | SLAP-2M, 1 to 4 mice in an enriched arena, 8 cameras, 74 sessions | `000641` | `000642` |

The data accompany the preprint "LUC3D: Multi-animal 3D pose tracking in the browser" ([doi:10.64898/2026.11.17.767188](https://doi.org/10.64898/2026.11.17.767188)).

## Layout

```
labs/talmo/
  code/                 Conversion code (see code/README.md)
    convert_luc3d_to_bids.py
    config.yaml           per-dataset metadata
    dandiset_metadata.yaml  the DANDI metadata of 000642 and 000643
    *.tsv                 subject and session tables sent by the lab
  containers/           The pinned, reproducible runtime (talmo.Dockerfile)
  envs/                 Loose environment declaration
  tests/                Integration tests + committed fixtures
    example_raw/          generated mock of dandiset 000641
    tables/               cut-down copies of the lab tables in code/, for the mock sessions only
    expected_output/      golden study trees the converter must reproduce, without the NWB files
    expected_nwb.json     the outline of each NWB file the converter must reproduce
  prompts/              The request record, the conversion plan and the NWB plan
  OPEN_QUESTIONS.md     What the conversion still depends on
  README.md             This file
```

## Provisional metadata

Values marked `PROVISIONAL` in [`code/config.yaml`](code/config.yaml) keep the conversion runnable. Replace them before treating the output as final. [`OPEN_QUESTIONS.md`](OPEN_QUESTIONS.md) lists each one, what it blocks, and what to ask.

The lab has since supplied dates of birth, genotypes and manipulations for MouseDyad-10M, and strains and estimated ages for SLAP-2M. What remains a placeholder is the sex of the SLAP-2M mice (`U`) and their identity, which the lab cannot recover beyond cohort level (see [`code/README.md`](code/README.md)). The preprint supplied the authors, funding, ethics approvals, recording labs, camera model and housing.

The NWB files carry their own provisional values, each marked `PROVISIONAL` in the description it affects: the timezone of the session start, which 2D track is which animal, and the frame and unit of the MouseDyad-10M camera calibration. [`code/README.md`](code/README.md) lists them under "The NWB file".

## Before the batch runs

The approved NWB plan gates the conversion of every session on one converted real session passing `dandi validate` and opening in Neurosift. Five real sessions were converted in the build sandbox and pass `pynwb` validation, NWB Inspector and `dandi validate` (results in [`code/README.md`](code/README.md), "Validation"). Neurosift cannot be reached from there, so that check is the requester's. Two questions in [`OPEN_QUESTIONS.md`](OPEN_QUESTIONS.md) are the requester's as well. Q18: the SLAP-2M side cameras hold so many short tracks that the busiest files are slow to open and a viewer lists only part of them. Q19: what Neurosift's source says it shows of the 3D and the linked videos.

## Dandiset metadata

The DANDI metadata of `000642` and `000643` (license, contributors, anatomy, related resources) is kept in [`code/dandiset_metadata.yaml`](code/dandiset_metadata.yaml), with the source of each value beside it. Both projects name it in `dispatch/projects.json`, so every dispatch run applies it to a draft that differs. To check or apply it by hand, run `dispatch/dandiset_metadata.py` from the repository root, with `EMBER_DANDI_API_KEY` set to an owner's key.

```bash
python3 dispatch/dandiset_metadata.py labs/talmo/code/dandiset_metadata.yaml
```

```bash
python3 dispatch/dandiset_metadata.py labs/talmo/code/dandiset_metadata.yaml --apply
```

The first command shows what would change. The second saves it and prints the archive's verdict. Each field the file names replaces that field of the draft whole. Fields it leaves out, such as the name and description, keep their current value. No `convert_command` names the file, so editing it never reconverts a session.

`tests/test_dandiset_metadata.py` checks that its authors and license agree with the BIDS `Authors` and `License` from `config.yaml`.

## Clean-up after a layout change

`dandi upload` never deletes, so files of an earlier output layout stay on the archive beside the new ones. Each project's `retired` globs in `dispatch/sessions.json` name them. Once the current code has converted and uploaded every session of the project, dispatch deletes the assets they match. `dispatch/prune_assets.py` does the same by hand. Without `--apply` it only reports, including any matched file whose content no remaining asset shares.

The leftovers of the layouts before Request 15 (the top-level `rawbids/`, the derivative's `beh/` folders, the documents under `sourcedata/`, SLAP-2M's `sub-multi`) were deleted by hand on 2026-12-11. The video and pose files among them all had identical copies in the current layout.

Request 21 moved shared metadata to sidecars at each dataset's root. The per-file sidecars it retired are the `retired` globs of both projects, so dispatch deletes them once every session is reconverted. Until then they override the root sidecars for the files they sit beside.

The NWB replaces the native pose files of the derivative, `*_pose.slp` and `*_pose.h5`, and the root sidecars that described them. They are `retired` globs too. Dispatch deletes them only after the current code has converted and uploaded every session, so every session has its NWB on the archive before its native pose files go. The lab's own files stay in the incoming dandiset `000641`. The derivative's `.bidsignore` keeps `*_pose.*` until then.

## The environment

The Python environment is declared in `envs/pyproject.toml`. It needs `pynwb`, `ndx-pose` (0.4 or newer, for its multi-camera types), `sleap-io`, `h5py`, `numpy`, `PyYAML` and `tqdm`, plus the external FFmpeg toolchain (`ffprobe`), a system package. The interpreter version (3.13) is pinned by the Dockerfile's base image and by the CI test job.

The declaration is intentionally not pinned. `containers/talmo.Dockerfile` resolves it fresh at build time, and the resulting image (by digest) is the reproducibility lock. The image holds only the environment. Code and data are mounted at run time.

## Run it with the container

Commands assume `labs/talmo/` as the working directory.

```bash
docker build -t talmo-ingest -f containers/talmo.Dockerfile .
```

```bash
docker pull ghcr.io/brain-bbqs/talmo-u01da063581-ingest:latest
```

```bash
docker run --rm -v "$PWD":/work -w /work \
    ghcr.io/brain-bbqs/talmo-u01da063581-ingest:latest \
    python code/convert_luc3d_to_bids.py \
        --input 000641 --output 000643 --dataset mouse-dyad-10m
```

```bash
docker run --rm -v "$PWD":/work -w /work \
    ghcr.io/brain-bbqs/talmo-u01da063581-ingest:latest \
    python -m pytest tests/ -q
```

## Run it locally

Requires Python 3.11 or newer and FFmpeg on `PATH`.

```bash
pip install "./envs"
```

```bash
python3 code/convert_luc3d_to_bids.py --input 000641 --output 000642 --dataset slap-2m
```

Each standardized dandiset receives a full second copy of its videos (105.5 GB for MouseDyad-10M, 188.9 GB for SLAP-2M). `--link hardlink` avoids the copy when input and output share a filesystem.

## Tests

One integration test per dataset runs the converter on `tests/example_raw/` and compares the result with `tests/expected_output/`. NWB files are not byte-stable, so each is compared through its outline in `tests/expected_nwb.json`: its metadata, every container with its links and descriptions, and the shape, type and a digest of every array (`tests/nwb_summary.py`). Further tests cover skipping converted sessions, reporting out-of-scope files, the empty-dandiset case and the identity rules. `ffprobe` is provided by a PyAV-backed shim, so no system FFmpeg is needed.

`tests/test_nwb.py` reads the mock deposit itself and checks that every array comes back from the NWB bit for bit and as float64, under the name the plan gives it. It also validates each file with `pynwb`, inspects it with NWB Inspector under DANDI's configuration, and checks the chunked layout a real session's arrays get. `tests/test_bids_validity.py` runs the BIDS validator on the expected output.

```bash
pip install "./envs[test]"
```

```bash
python -m pytest tests/ -q
```

The fixtures are generated, not lab data. `tests/generate_fixtures.py` synthesizes them from the layout of the real deposit, with fewer cameras, three skeleton nodes and five-frame arrays. Their pose values are ramps of distinct numbers that float32 cannot hold, with the gaps real files have. One mock camera has more 2D tracks than animals, as one camera of the real deposit does. Rebuild them with the `dev` extra after an intended change.
