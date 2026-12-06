# chang-U01DA063534-ingest

Conversion pipeline for Steve Chang's Yale project, “Toward comprehensive
models of naturalistic cooperation and competition in primates.” It converts
partial dyadic sessions from incoming Dandiset `000517` into a cohort-oriented
[BEP047](https://github.com/bids-standard/bids-specification/pull/2231) tree in
standardized Dandiset `000556`. The lab's own NWB files go into a BIDS
derivative beside it. See the repository [README](../../README.md) for how lab
pipelines are organized.

## Layout

```text
labs/chang/
├── code/                 converter, configuration, and mapping documentation
├── containers/           reproducible runtime image recipe
├── envs/                 loose Python dependency declaration
├── tests/                partial-session input and golden BIDS output
├── prompts/              verbatim requests and decisions
├── OPEN_QUESTIONS.md     provisional metadata and interpretations
└── README.md
```

Sessions may initially contain AVIs, behavioral JSON, or both. Cohort and
session identities do not depend on which modality arrived first. A later run
adds missing videos and rebuilds events from the currently available JSON.

The 2026-12 upload (`20261105_Mele_Mew`) added a seventh, overhead camera,
`Take_` filenames whose camera numbers repeat, and a lab-built NWB file with
SAM masks, 3D centre of mass and camera calibration. Videos are numbered by
device serial (Q9).

The lab-built NWB is copied whole into
`derivatives/pipeline-samcom/sub-<cohort>/ses-<date>/sub-<cohort>_ses-<date>_behavior+image.nwb`
(Q8). The converter fills in what DANDI needs and changes nothing else. It sets
the subject and session ids to the BIDS labels, writes species, sex and an age
range from the subject record, and adds the experimenters, the experiment
description and the camera models. Its video links now point at the BEP047
videos by relative path. A JSON sidecar and the file's own notes list every
field changed with its original value. The lab's `obj0`/`obj1` animal
identities are kept unmapped. The dandiset root is a BIDS study dataset, so
DANDI validates the derivative and leaves `sourcedata/` to the BEP047 schema.

The individual metadata requested for provenance is written under
`sourcedata/raw/participants.tsv`. The BIDS `participants.tsv` contains one
`sub-cohort<id>` row per dyad and a comma-separated `participant_ids` column
linking back to those individuals.

## Environment

`envs/pyproject.toml` is intentionally unpinned. The container build resolves
it, and the resulting image digest is the reproducibility lock. Python 3.13 is
provided by the `neurodebian:trixie` base image. FFmpeg supplies `ffprobe`.
`h5py` edits the copied NWB files. The test extra adds `pynwb` and
`nwbinspector` to build the NWB fixture and validate the output.

Build and run locally:

```bash
docker build -f labs/chang/containers/chang.Dockerfile \
  -t ghcr.io/brain-bbqs/chang-u01da063534-ingest:latest labs/chang

docker run --rm \
  -v /data:/data \
  -v "$PWD":/repo \
  ghcr.io/brain-bbqs/chang-u01da063534-ingest:latest \
  python3 /repo/labs/chang/code/convert_raw_to_bids.py \
    --input /data/000517/sourcedata/raw \
    --output /data/000556 \
    --config /repo/labs/chang/code/config.yaml
```

Run locally without the container after installing FFmpeg and the environment:

```bash
python3 -m pip install './labs/chang/envs[test]'
python3 labs/chang/code/convert_raw_to_bids.py \
  --input /data/000517/sourcedata/raw \
  --output /data/000556 \
  --config labs/chang/code/config.yaml
```

## Tests

The AI-generated integration test converts committed video-only, JSON-only
and 2026-12-layout sessions, compares the complete result with the golden
output, adds the missing modality to both inputs, and confirms that a second run
enriches the existing sessions. The 2026-12 session carries a few-kilobyte
stand-in for the lab's NWB. NWB files are compared through the structural
summary in `tests/expected_nwb.json` (`tests/nwb_summary.py`), since HDF5 is
not byte-stable. Further tests check that the standardized NWB keeps every lab
object, passes schema validation and the DANDI nwbinspector profile, and links
videos that exist. Others cover the failure exits, pending sessions, colliding
camera numbers, a lab NWB whose video is missing, and one-session runs over a
seeded `sessions.tsv`.

```bash
python3 -m pytest labs/chang/tests -q
```

Regenerate fixtures only after intentional output changes:

```bash
python3 labs/chang/tests/generate_fixtures.py
```

## Provisional metadata

The exact marmoset species, behavioral code meanings, root-session task,
camera details, timezone, the NWB `lab` field, and the lab's animal identities
remain provisional. See
[OPEN_QUESTIONS.md](OPEN_QUESTIONS.md). Values are visibly marked and should be
replaced before the standardized output is treated as final.
