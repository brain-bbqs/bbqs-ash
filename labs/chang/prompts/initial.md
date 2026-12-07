# Session: BEP047 conversion setup for the Chang lab

This session sets up the Chang lab conversion from incoming Dandiset 000517 to
standardized Dandiset 000556, beginning with source-data intake and a BEP047
source-to-output mapping for review before any conversion code is written.

## Request 1 — Set up the Chang lab conversion

> Please set up a new conversion for the Chang lab, working through the
> new-conversion skills in .agents/skills/ in order: lab-intake, then
> lab-conversion-plan, then stop for my review of the plan before running
> lab-scaffold and lab-register. Finish with lab-lessons, encoding anything
> this conversion taught back into the skills.
>
> - Lab / PI: Chang, Yale University
> - Grant award number: U01DA063534
> - Project name: Toward comprehensive models of naturalistic cooperation and competition in primates
> - Incoming dandiset: https://dandi.emberarchive.org/dandiset/000517
> - Standardized output dandiset: https://dandi.emberarchive.org/dandiset/000556
> - Data standard: BIDS (BEP047) for video (.avi) files and map the json file contents to a common events.tsv and json sidecar
> - Metadata: See the folder Code/data-ingest-task-force/temp_data/chang/000517 for the unstandardized dataset. There are data for 3 sessions with each session consisting of 2 subjects (dyadic interactions). Each session should have video (.avi) files that are paired with event and other session metadata information (.json) files.
> - Expected output example: Please see the BEP047 examples on this PR to help format the output: https://github.com/bids-standard/bids-examples/pull/523/changes.

## Request 2 — Approve and refine the conversion plan

> 1. The reason is because the data that has been shared with us is incomplete as it does not have all modalities for all sessions. Some modalities only have video data (.avi), while others only have behavioral events (.json). Can we please make things work so that for now each session may have different modalities but once additional data is shared in the future we can standardize the more complete set of data?
>
> 2. The species is marmosets
>
> 3. Yes, those interpretations seem correct for now. Let's proceed with that and I may need to update later.
>
> 4. These specific labels are not known right now. Please suggest how we can standardize the data for now and add those at a later point.
>
> 5. For handling dyadic interactions, let's use `sub-cohort<id>` (e.g., `sub-cohort1`, `sub-cohort2`, etc.). In participants TSV refer to single ID as 'cohort' and minimal metadata values; use BIDS study structure and under sourcedata/raw contain semi-standardized participants.tsv of actual listing of individual subject metadata (standardized cohort values and data streams will be under sourcedata/rawbids). In the sourcedata/rawbids/participants.tsv add a new column along the lines of particpant_ids which can be comma-separated string of participant IDs from the sourcedata/raw/participants.tsv.
>
> 6. Full PI name is Steve Chang. Experimenters let's list Taylor Wise and Jeffrey Walker. For metadata contact we can put Taylor Wise. No prior conversion code exists. I don't have camera manufacturer information yet.
>
> 7. I provided access to these URLs, so let me know if you have trouble

## Request 3 — The silent first run and the 2026-12 upload

The first dispatch run (2026-12-04) converted nothing and still recorded all
four sessions as converted and uploaded. Its one-session downloads lacked
`SubjectRecord.csv`, and the converter exited 0 without cohort metadata.

> been havin all kinds of problems lately

> oh yeah theres new chang data too so make sure its compatible - I think they added some new data streams

Dispatch now downloads the subject table with each session, seeds
`sessions.tsv`, and fails a session whose conversion exits 0 without output.
The converter reports unconverted session folders through `--results` and exits
1 when sessions fail or nothing converts. The 2026-12 upload's new streams are
handled as follows. The overhead seventh camera and the repeated `Take_`
camera numbers are resolved by device serial (Q9). The lab-built NWB file is
reported and left for the requester (Q8).

## Request 4 — The lab-built NWB

> merge the NWB lab content with w/e else is missing from it and make sure it has all the required info for validation; if ecephys ensure BEP032 compliant

The 20261105 NWB is now copied whole into a BIDS derivative,
`derivatives/pipeline-samcom/`, and the dandiset root became a BIDS study
dataset (Q8). Its subject and session ids follow the BIDS tree. Species, sex
and an age range come from the subject record, and experimenters, experiment
description and camera models from `code/config.yaml`. Its video links point
at the BEP047 videos. The lab's `obj0`/`obj1` identities stay unmapped and its
`lab` field is provisional (Q10). Neither the NWB nor Dandiset `000517` holds
ecephys, so BEP032 does not apply. Running the BIDS validator on the output
also showed that BEP047 requires `StartTime` in each video sidecar, which is
now written.
