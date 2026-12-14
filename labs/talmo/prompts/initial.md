# Session: BIDS study conversion for the Talmo lab LUC3D deposits

Setting up the Talmo lab conversion. One incoming dandiset (`000641`) holds two LUC3D collections, `MouseDyad-10M` and `SLAP-2M`. Each becomes its own standardized BIDS study dataset, with the behavioral videos as a BEP047 raw BIDS dataset and the pose products under `derivatives/`. The session runs the new-conversion skills in order and stops for plan review before any code is written.

---

## Request 1 — Set up the conversion

> ```
> Please set up a new conversion for the Talmo lab, working through the
> new-conversion skills in .agents/skills/ in order: lab-intake, then
> lab-conversion-plan, then stop for my review of the plan before running
> lab-scaffold and lab-register. Finish with lab-lessons, encoding anything
> this conversion taught back into the skills.
> ```
>
>
> its one incoming dataset, 000641, two folders (luc3d/MouseDyad-10M, SLAP-2M)
>
> each folder to a separate standardized dataset (000643 and 000642) respectively
>
> BIDS-Study with the sourcedata being the BEP047 valid behavioral videos with as much metadata extracted as possible (similar to Kemere lab); then the pose and other details go to `derivatives/`

(No files were attached. The source tree and its metadata files were read from the archive, see the plan's "Evidence actually inspected".)

### What happened

- lab-intake: listed all 4,402 assets of `000641` through the archive API and read the lab's own READMEs, manifests, master sheets, QC tables, skeleton, calibration files, and one representative file of every other kind.
- lab-conversion-plan: drafted [`conversion-plan.md`](conversion-plan.md) and stopped for review, as asked.

---

## Request 2 — Plan decisions

> rawbids; an way to add ID to unique dyad based on unique combinations of subject IDs?; first pass less keep native .slp and other, will deal with NWB in the future; I assume via luc3d all cameras are on the same time stream but keep an eye on the supplementary file contents to see if they have anything like timestamps or offsets; yes, derivatives/models unless each is one to one with the .slp output in which case bundle it closer to the `derivatives/pipeline-SLEAP` entry; talmo is fine

### What happened

- Raw BIDS dataset moved to a top-level `rawbids/`.
- MouseDyad-10M subjects are now one per unique pair of animal IDs.
- Looked for timestamps and offsets in every kind of supplementary file: the SLEAP `.slp` files, the analysis and 3D `.h5` files, the calibration files, the QC tables and the video containers. None holds per-frame timestamps or per-camera offsets, and video timestamps are evenly spaced. `StartTime` stays 0.
- Each collection has one model pair behind its SLEAP output, so the models went to `derivatives/sleap/models/`. This reading of the request is recorded as Q13.

---

## Request 3 — The paper

> are oyu able to read the corresponding paper to get any of that other info?

### What happened

- Found the preprint, "LUC3D: Multi-animal 3D pose tracking in the browser" (bioRxiv, doi:10.64898/2026.11.17.767188). It could not be read, because `biorxiv.org`, `doi.org` and `crossref.org` are outside the sandbox's network allowlist.
- Read the lab's public dataset cards on Hugging Face instead (`talmolab/mouse-dyad-10M`, `talmolab/slap-2m`). They supplied strains, sexes, the animal ID format, the hardware synchronization of MouseDyad-10M, the license and the recording labs. Each value in `code/config.yaml` cites its source.
- lab-scaffold, lab-register and lab-lessons then ran. What is still missing is in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md).

---

## Request 4 — One derivative dataset, and per-subject information

> maybe put both under derivatives/pipeline-luc3d?
>
> did you get all the per subject info you needed?

### What happened

- The 2D pose, the 3D pose, the calibration and the models now sit in one derivative dataset, `derivatives/pipeline-luc3d/`. This resolves Q13.
- Per-subject information is incomplete. What is known and missing per animal is recorded as Q14 in [`../OPEN_QUESTIONS.md`](../OPEN_QUESTIONS.md).

---

## Request 5 — Genotype

> you don't think all mice are wildtypes?

### What happened

- Agreed that they almost certainly are. The dataset cards name only standard strains and no transgenic line. Q14 now records genotype as presumed wild type, not as missing. It is not written into `participants.tsv`, since no source states it.

---

## Request 6 — Partial information from the lab

> some partial information from them ATM
>
> Proceed and we will backfill any updates
>
>
> ```
> 9 CD-1 mice, 4 male and 5 female, recorded in 18 male–female pairings over 55 sessions (Aug 27 – Sep 8, 2025)
> • Males: 178621, 181321, 181322, 181323
> • Females: 164332, 177397, 181312, 181313, 181315
> • Track 0 is always the male and track 1 the female. Track names like 181321_0 are <animal ID>_<number of tail marks>, so the ID is the part before the underscore.
> • Ages: not in our records. I’m checking with the experimenter (Bartul) for birth dates and will send them when I have them.
> • Attached: a per-subject table and a session → subject map.
>
> SLAP-2M
> • 16 mice in total: 8 CD-1 (Charles River 022), 4 C57BL/6J (Jackson 000664) and 4 BALB/c (Taconic BALB/cAnNTac)
> • Individual animals weren’t given IDs in the SLAP-2M metadata. Per session we only have counts of white, agouti and black mice (columns white_mice, agouti_mice and black_mice in data_sheet.csv). I’m checking with the people who ran the recordings whether per-animal sex, age and coat color can be recovered.
>
> Genotype
> • As far as I know, all are wild type, with no genetic modifications. CD-1 is outbred, and C57BL/6J and BALB/c are inbred stock strains. I’m confirming with the experimenters.
>
> Session 20250904_183921
> • Yes. One camera (21369048) swapped the two animals’ identities in its raw 2D tracking, and that swap went into the 3D, so the 3D is corrupted over frames ~42,000–115,000. We excluded the session from the paper and from the release, which is why MouseDyad-10M has 55 sessions. It’s listed under “Known issues” in the dataset card.
> ```

(Attached: `slap2m_sessions_animals.csv`, `mousedyad10m_subjects.csv` and `mousedyad10m_sessions_subjects.csv`, relayed from the lab. Committed verbatim under `code/`.)

### What happened

- The three tables are committed beside the converter and copied into each study's `sourcedata/`. The session map agrees with the 3D files of the deposit for all 55 sessions.
- `participants.tsv` gained `genotype` (`wild type`), and for MouseDyad-10M `male_age` and `female_age`, which are `n/a` until birth dates arrive. The SLAP-2M strains carry their suppliers, and its `sessions.tsv` gained an `animal_ids` column, also `n/a` for now.
- The lab's subject table is now checked against the track order of every session.
- Session `20250904_183921` is no longer converted, and is excluded from dispatch discovery.

---

## Request 7 — Hash the lab tables, and track the backfill

> name the lab tables in the registered command
>
> raise issue so we dont forget to update

### What happened

- The converter takes `--tables`, and both registered commands pass the lab tables through it. Dispatch hashes them, so a backfilled table reprocesses its dataset on the next run.
- Opened an issue listing what the lab still owes and where each value lands.

---

## Request 8 — Run the BIDS validator, and ages in the paper

> run the BIDS validator on a converted sample session (remotely ofc, just using a mock of file content but actual sidecar content)
>
> also do the papers say generally, 'adult mice' or anything like that

### What happened

- Converted one real session of each collection, replaced the video and pose bytes with placeholders, and ran validator 3.0.2 against the schema built from BEP047 PR head `61fdc19`.
- It found one error. `scans.tsv` listed each video as `ses-<label>/beh/<file>`, and the validator resolves those paths from the directory of the `scans.tsv` itself. They are now `beh/<file>`.
- The derivative dataset gained a `.bidsignore`, since its `_pose` and `_calibration` files and `models/` are outside the schema.
- With both changes, `rawbids/`, the study root and the derivative each validate without errors. The results table is in `code/README.md`.
- The preprint is still unreadable from the sandbox. Neither dataset card nor the lab's figures repository states an age or says "adult".

---

## Request 9 — How a study is validated

> obviously bidsignore does that but why are you saying that cant go under derivatives? anything can go under derivatives

> well there is validating the study root then validating each other subdataset from its root

### What happened

- Agreed. Anything may sit under `derivatives/`, and the study root validated cleanly before the `.bidsignore` existed. The `.bidsignore` is what lets the derivative pass when it is validated from its own root, so it stays.
- The validation notes now describe that two-step procedure and no longer treat `--recursive` as a concern.

---

## Request 10 — The preprint

> thought I added the PDF previously... here you go

(Attached: `2026.11.17.767188v1.full.pdf`, the bioRxiv preprint, version 1. Not committed.)

### What happened

- Read the methods, Table 1, the acknowledgments and the author contributions.
- The preprint gives no age and never calls the animals adult. On housing it says only "All mice were kept on a reverse 12/12 dark/light cycle."
- Now taken from it, and cited in `code/config.yaml`: the 16 authors in order, the funding list, the Princeton and Salk IACUC approvals, the recording lab of each collection (Murthy for MouseDyad-10M, Falkner for SLAP-2M, both at the Princeton Neuroscience Institute), the camera model (FLIR Blackfly S) in every video sidecar, and Anipose as the calibration tool.
- It confirms what the dataset cards and the lab's reply said about strains, suppliers, sexes and track order. It does not name the triangulation tool (Q11).

---

## Request 11 — No `.bidsignore`

> explain why we need
>
>
> ```
> /models
> *_pose.*
> *_calibration.*
> ```

> you dont need a pose suffix if its in derivatives. no bidsignore should be necessary

### What happened

- Removed the `.bidsignore`. The derivative is a non-compliant derivative, which BIDS allows under `derivatives/`, and the study root validates without it.
- Recorded what the validator does when pointed at the derivative's own root with no `.bidsignore`: 27 `NOT_INCLUDED` errors, one per pose, calibration and model path. The derivative is therefore documented as not being a validation target.

---

## Request 12 — Flat derivative sessions

> once again, derivatives can contain nearly anything

> where di you get the DeviceSerialNumber

> uhhh are you sure it was anipose not luc3d? used in the luc3d paper?

> OH maybe the problem is those derivatives as you have them try to claim they are beh/ modality; you can drop that and just use sub/ses organization but flat contents otherwise in each

### What happened

- `DeviceSerialNumber` is the MouseDyad-10M camera folder name, which the lab README, the dataset card and the preprint all call the camera serial.
- The preprint says the calibrations of both collections "were performed in Anipose" (4.6). It names no triangulation tool, and says the MouseDyad-10M 3D "was not made with LUC3D". Nothing changed.
- The derivative no longer has a `beh/` folder. Its files sit flat in each `sub-*/ses-*/` folder.
- Checked whether that changes the validator's verdict on the derivative root. It does not: the files are still `NOT_INCLUDED`. The study root and `rawbids/` still pass.

---

## Request 13 — `.bidsignore` back, where it is needed

> i dont see a dataset_description with dataset type 'derivative' at https://github.com/brain-bbqs/data-ingest-task-force/tree/claude/lucid-franklin-razop9/labs/talmo/tests/expected_output/mouse-dyad-10m/derivatives

> is it because you named with like _pose.*? maybe it doesnt like you attempting to label that entity

> is that how openneuroderivatives does it

> ok put the bidsignore back but only at the relevant levels where its needed

### What happened

- The derivative's `dataset_description.json` sits in `derivatives/pipeline-luc3d/`, one level below the folder linked.
- Tested the naming idea on a minimal derivative. The validator rejects any file it has no rule for, whether it is named `sub-01_ses-01_desc-arena_pose.h5`, `points3d.h5` or `calibration.toml`, so the suffix is not the cause.
- OpenNeuroDerivatives datasets (`ds000001-fmriprep`, `ds000001-mriqc`, `ds000102-fmriprep`) each pair a derivative `dataset_description.json` with a `.bidsignore` at the dataset root.
- Restored the `.bidsignore`, at the root of `derivatives/pipeline-luc3d/` only. The validator reads it at a dataset's root, and that is the one dataset with files outside the schema. The study root and `rawbids/` have none. The flat session folders stay.

---

## Request 14 — Keep the LUC3D name

> "The preprint does not name the triangulation tool, PROVISIONAL (Q11)" WDYM is that not luc3d itself?

> should we rename it to derivatives/pipeline-sleap-anipose then

> idk man I guess just call it luc3d and drop the anipose for confusion? this is bizarre

### What happened

- The preprint says of the MouseDyad-10M 3D, "The reference was not made with LUC3D", and names no triangulation tool for either collection. `sleap-anipose` would have been a guess.
- The folder stays `derivatives/pipeline-luc3d/`, named after the project. `GeneratedBy` now lists SLEAP and LUC3D. The Anipose entry is gone. The LUC3D description says what was done to the 3D without claiming the LUC3D tool did it.

---

## Request 15 — `rawbids` under `sourcedata`, documents under `derivatives`

> rawbids should be under sourcedata
>
> all these random files under sourcedata should be under derivatives

### What happened

- The raw BIDS dataset moved from a top-level `rawbids/` to `sourcedata/rawbids/`, where the original request and Kemere have it.
- The lab's README, manifest, quality tables, master sheets, skeleton and subject tables moved from `sourcedata/` to `derivatives/pipeline-luc3d/docs/`. A subfolder keeps the lab's `README.md` apart from the derivative's own `README`.
- `sourcedata/` now holds only `rawbids/`. The derivative's `.bidsignore` gained `/docs`.
- The study root, `sourcedata/rawbids/` and the derivative each still validate without errors.

> the slap2m_sessions_animals.csv should be
>
> let go with sub-cohort-<id> for each unique combination of individuals as indicated by the provided approximate subjects table

> also convert all csv to tsv

- SLAP-2M no longer uses `sub-multi`. Each session's subject comes from its white, agouti and black counts in the lab's session table, for example `sub-cohortW1A0B1`. The 74 sessions fall into 9 cohorts. A BIDS label cannot contain a hyphen, so the label is `cohort...` and not `cohort-...`. The first line of that message arrived cut off.
- The three lab tables under `code/` are now TSV. The CSV tables of the deposit (`manifest`, `qc_sessions`, `qc_views`) are written as TSV in `docs/`. The standardized output holds no CSV.

> all recordings occur on unique days right, no overlap?

> ok; what I think we will do is in the main participants.tsv is do that treatment of cohorts, then provide a second mice.tsv and mice.json file in sourcedata (above rawbids/) explaining each day it was different mice and mice were not coregistered by ID across days, so it is possible that the same color mouse is the same mouse across days

- Recordings do not fall on unique days. MouseDyad-10M has 55 sessions on 7 days and SLAP-2M has 74 on 5. None overlap in time.
- `participants.tsv` keeps the cohort treatment. `sourcedata/mice.tsv` and `mice.json` now list the individual mice. For SLAP-2M each row is a per-day placeholder, and `mice.json` explains that mice were not matched across days. For MouseDyad-10M it is the lab's nine animals.

> what did you determine previously about strains?

> well, so that would mean that the white coat subjects are either CD-1 or BALB/c, and the other coat colors are the third?

> so you're saying they forgot to mention a strain?

> ```
> The SLAP-2M dataset was created with eight CD-1 mice (Charles River
> Strain Code 022), four C57BL/6J mice (Jackson Laboratory Strain Number 000664), and four BALB/c mice
> (Taconic Biosciences BALB/cAnNTac)
> ```

> leave strain as n/a for now but include these details in the description of its json

- The three strains give two coat colors, since CD-1 and BALB/c are albino and C57BL/6J is black. The lab's session table has three: white, agouti and black. No source says which is which.
- `strain` stays `n/a` in the SLAP-2M `mice.tsv`. Its description in `mice.json` now gives the strains with their suppliers, the mismatch with the three coat labels, and the likely reading, marked as an inference.

> ok the mouse_skeleton.toml is great for the derivatives/pipeline/docs
>
> but the sessions_subjects/subjects ones move to general outer level BIDS-Study docs since it applied to both source and derivatives; ditto for qc

> and manifest too I'd say

- The lab's subject and session tables, the quality tables and the manifest moved to `docs/` at the study root. By the same reasoning the lab's `README.md` and the SLAP-2M master sheets went there too, since they describe the videos and the pose alike.
- `mouse_skeleton.toml` stays in `derivatives/pipeline-luc3d/docs/`.

> although if its the only file under derivatives/pipeline/docs then maybe just pop out as a single file next the dataset description

- `mouse_skeleton.toml` now sits at the root of `derivatives/pipeline-luc3d/`, beside its `dataset_description.json`. The derivative has no `docs/` folder.

> you can trim down the number of sessions in expected output to only a handful (and enforce that in agents rules going forward; there is rarely a reason to use more than is necessary to understand repeated structure)

- The mock had three sessions already, but the expected output carried the lab's full tables: 55 and 74 session rows, and a mice table built from all of them. The tests now use cut-down copies under `tests/tables/` with only the rows the mock sessions need.
- `AGENTS.md` and the scaffold layout contract now say to keep fixtures and expected output to a handful of sessions and rows.

---

## Request 16 — Placeholders so the conversion can ship

> ok just push placeholders (like 'unknown'; 'U' for sex) and generic ranges (like the usual ISO duration for adult mice in weeks) so we can get this done and raise an issue so we don't forget

### What happened

- Before this was built, the lab's answers arrived (Request 17), so most placeholders became real values. The ones that remain are the SLAP-2M sex (`U`), the white mice being "CD-1 or BALB/c", and age ranges in weeks.
- The tracking issue (66) was updated with what is still a placeholder.

---

## Request 17 — The lab's answers on the animals

> actualyl we just got some info by chance
>
>
> ```
> MouseDyad10M:
> Here are the details for the nine mice. All were bred in our lab colony.
> Age at recording
> Males (178621, 181321, 181322, 181323): born 2025-04-27, so 17–19 weeks old at recording.
> Females (164332, 181312, 181313, 181315): born 2025-04-08, so 20–22 weeks old at recording.
> Female 177397: born 2025-04-15, so 19 weeks old at recording (Aug 27 and 29 only).
> Genotype and manipulations
> The four males are wild-type CD-1 mice with no genetic manipulation.
> The five females are Esr1-Cre heterozygotes on a CD-1 background. All five received AAV-flex-taCasp3-TEVp injections in the PAG to ablate Esr1+ PAG neurons before these recordings. Please describe them as manipulated rather than wild type.
> ```

> ```
> SLAP-2M:
> The agouti are the hardest to track down, apologies but my notes from that fall were by taking photos of the cage numbers so that I’d have time-stamped pics to match to cage cards, and I lost that phone at a bar the following spring, so dates of birth are estimates. There was only a few cages total that I used, mostly littermates, and they were about 10 weeks old at the time.
> A list of the animals with ID, sex, strain, coat color and age (or DOB) if you have one
> CD1: Charles River Strain Code 022
> DOB 8/1/2022
>
> C57BL/6J: The Jackson Laboratory Strain Number 000664
> DOB 7/15/2022
>
> Balb/c: https://www.taconic.com/products/mouse-rat/standard-strains-and-stocks/balbc
> DOB 8/15/2022
>
> Agouti: (From our lab tech: it’s most likely that you used the esr1-flox line that we originally got from Jessica Tolkuhn’s lab from CSHL a few ago and we were breeding them in-house)
> DOB 8/22/2022
>
>
> Ideally, which animals were in each session (the sessions are from Oct 7–30, 2022). If that can’t be recovered, the cohort-level numbers are fine.
> Unfortunately it’ll just have to be cohort-level. There was a single female, and the rest were males. I can look through the 70 vids if needed, I can tell by eye which one is the female, she was much smaller.
>
> One thing that doesn’t add up: the sheet has an agouti mouse in 42 of 74 sessions, but CD-1 and BALB/c are white and C57BL/6J is black. Was one of the strains something else, or is “agouti” a label for something other than coat color?
> See above, 1d
>
> Confirmation that they’re all wild type as well
> Yep correct except for agouti, potentially an esr1 flox, but without a cross there would be no effect
> ```

> so obviousl use age range not DOB there

> 3 hyperlinks too
> https://www.taconic.com/products/mouse-rat/standard-strains-and-stocks/balbc
> https://www.jax.org/strain/000664
> https://www.criver.com/products-services/find-model/cd-1r-igs-mouse?region=3611

### What happened

- **MouseDyad-10M.** The subject table now holds each animal's date of birth, genotype and manipulation. `sessions.tsv` gives each animal's age on the day, in ISO 8601 days. `participants.tsv` and `mice.tsv` describe the females as Esr1-Cre heterozygotes with the PAG ablation, not as wild type. A pair's `sex` is `O`.
- **SLAP-2M.** Strain and genotype now follow coat color: black is C57BL/6J, agouti is most likely the Esr1-flox line, and white is "CD-1 or BALB/c". This also settles what "agouti" meant. Ages are ranges in ISO 8601 weeks per coat color, not dates of birth, because the lab called its dates estimates. `sex` is the placeholder `U`. The unused `animal_ids` column is gone, since identity stays at cohort level.
- The ages check out against the lab's own summary: males 122 to 134 days (17 to 19 weeks), females 141 to 153 days (20 to 22 weeks).
- The three supplier links are in `coat_groups` of `config.yaml` and in a `strain_url` column of the SLAP-2M `mice.tsv`.

---

## Request 18 — Pair sex

> subject sex "U" not "O"

> although for the 'cohort' I guess OK to say "O"

### What happened

- A MouseDyad-10M pair's `sex` in `participants.tsv` is now `U`. Each animal's own sex stays in `sourcedata/mice.tsv`.
- A SLAP-2M cohort's `sex` is `O`. The placeholder mice in its `mice.tsv` stay `U`, since which one was the female is not recorded.

---

## Request 19 — Strain names, with supplier fields beside them

> keeps strains as just the codes and then add other optional field (bids tables not NWB) for supplier and supplier code

### What happened

- `strain` in `participants.tsv` and `mice.tsv` now holds only the strain name, such as `C57BL/6J`. Two new columns, `strain_supplier` and `strain_supplier_code`, hold the supplier and its catalog code, such as `The Jackson Laboratory` and `000664`.
- For a line bred in the lab's colony the supplier says so and the code is `n/a`.

---

## Request 20 — Check BIDS validity in CI

> does the CI here check if that expected output is BIDS valid?

> well it should recurse down from the study root and refer to BEP047 for both

> but yeah bids validator lets you specify what schema URL to do and BEP PRs mint a schema in their docs

> basically the same way the bids-examples dev-prs works

### What happened

- CI did not check it. It only compared the converter's output with the committed tree.
- Added `tests/test_bids_validity.py` to this lab and to Kemere. It runs the BIDS validator against the BEP047 schema that the proposal's pull request publishes in its preview docs, as `bids-examples` does.
- For this lab it finds every dataset below each study root and validates each from its own root. The validator's own `--recursive` flag was tried and not used: it descends only into `derivatives/`, so it never reaches `sourcedata/rawbids/`, and it does not apply the derivative's `.bidsignore`.
- The preview host is not reachable from the build sandbox, so the tests were run there against a local export of the same pull request, through `BIDS_SCHEMA`.

---

## Request 21 — Dandiset metadata, license, and a leaner study

> Some minor improvements need for talmo slap/dyad datasets
>
> mostly need you to programatically set (likely from some YAML file on the repo) the Dandiset metadata; it has award number which is good; need to add contributors (as seen from the papers); fine to just say 'brain' for anatomy, or possibly 'body' if there is a reference for that? this is not neural in basis but DANDI is really pushing anatomy these days

> also add me as data curator dcite role, not included in citation. talmo is contact person

> also gotta set license. inherit from HF version, or IDT DANDI allows MIT but CC-BY 4.0 is fine too

> also I think the README under docs/ might need to be updated

> also qc_sessions.tsv seems like it might have inconsistnet number of cols

> do we require the sex column in participants.tsv under sourcedata/rawbids? since they are all `n/a` since it is technically a cohort as documented by the subjects table in the docs

> are the notes column ever not n/a in the sessions.tsv files?

> (on https://dandi.emberarchive.org/dandiset/000643 that is)

> (LMK if you need API token)

> evaluate the dataset for the BIDS inheritance principle as well; it would be nice if there's anything we can 'percolate up' (there should be some helper functions in bids-utils for this but IDK if it works for BEP047)

> would it be at all possible to consolidate the many derivative outputs for the luc3d pipeline into NWB? the pose predictions, metadata? Maybe not the calibrations, idk

> also if you are the one minting all those JSON files next to the .h5 and .slp files it feels excessive for a derivatives dataset

> also overall output dataset needs to be claened up - looks like rawbids is repeated, should be under sourcedata only

### What happened

- `code/dandiset_metadata.yaml` now holds the DANDI metadata of both dandisets, set with the new `dispatch/dandiset_metadata.py`. The contributors are the 16 preprint authors in order, with the roles its author contributions name: Mimica collected and curated MouseDyad-10M under Murthy, and Oline collected SLAP-2M under Falkner. Pereira is the contact person, with the email and Salk ROR of his entry in dandiset `000564`. The requester is a data curator outside the citation. Every funder of the acknowledgments is listed, with its award number where it has one. The existing U01DA063581 entry is kept.
- Anatomy is "multicellular organism" (UBERON:0000468), UBERON's term for the whole body, which the pose covers. MouseDyad-10M adds "brain" (UBERON:0000955), since its females had Esr1+ periaqueductal gray neurons ablated. The ontology service was not reachable from the build sandbox, so the two identifiers were not looked up there.
- The archive offers only CC0 1.0, CC-BY 4.0 and CC-BY-NC-SA 4.0, not MIT, so both dandisets and the BIDS `License` are now CC-BY 4.0, the preprint's license. Q9's license part is resolved.
- Both drafts were `Invalid` for lacking a license. After `--apply` both are `Valid`.
- "The README under docs/" was read as the lab README the converter copies into each study's `docs/`. It describes the deposit's layout, CSV names and 56 sessions. It is now headed by a note saying so, pointing at this study's layout, and naming the session the lab excluded.
- `qc_sessions.csv` ends in an `issues` column that is empty in every row of both collections, so every line of the TSV ended in a bare tab, which viewers that trim lines read as one column short. `qc_views.csv` and `master_sheet.tsv` have empty cells too. Every table written to `docs/` now has `n/a` in its empty cells, as BIDS requires. Headers stay as the lab wrote them.
- BIDS only recommends `sex` in `participants.tsv`. It was a constant placeholder there (`U` for every pair, `O` for every cohort), so the column is gone. Each animal's sex stays in `sourcedata/mice.tsv`.
- `notes` in `sessions.tsv` of `000643` is filled for two of 55 sessions: `20250904_140306` (fragmented 2D of camera 21372316) and `20250905_203607` (elevated triangulation error). In SLAP-2M it is always `n/a`, since its known issues are not per session. It was left in place.
- Inheritance, measured on the real sidecars. The scans and sessions sidecars were identical in every subject and session, so each is now one `scans.json` and `sessions.json` at the raw dataset's root. Of the video sidecar keys, only what comes from the config moves to a root `video.json`: camera make and model, `StartTime`, `Synchronization` and SLAP-2M's `SourceEncoding`. The ffprobe fields were also constant on the real data, but stay per video, since a converter that sees one session at a time cannot know that.
- `bids-utils` (0.1.2) has `aggregate_metadata`, which hoists keys identical across all sidecars of one suffix to their common parent. It is purely name-based, so it would run on BEP047 names, but it was not used: the converter writes the shared sidecars itself, so a rerun does not undo them.
- The derivative's per-file sidecars, minted by the converter and repeating the description, units and skeleton beside every file, are gone. One sidecar per kind sits at the derivative's root instead. What varied per file is in the raw dataset already: frame rate in the video sidecars, source folder and track names in `sessions.tsv`. All calibration files share one `calibration.json`, since BIDS allows one applicable sidecar per level.
- The validator cannot run in the build sandbox, so CI is the first to check the root sidecars.
- The archive still held every earlier layout: a top-level `rawbids/`, the derivative's `beh/` folders, the documents under `sourcedata/` and SLAP-2M's `sub-multi`. The new `dispatch/prune_assets.py` deleted them, 1,948 assets from `000643` and 5,638 from `000642`. Every video and pose file among them had an identical copy in the current layout. Only superseded metadata files were unique. The per-file sidecars this request retires are to be deleted the same way once dispatch has reconverted every session.
- NWB was assessed, not started. It is possible with `ndx-pose`: each session's per-camera 2D SLEAP files and its 3D pose as `PoseEstimation` containers sharing one `Skeleton`, the cameras as devices, and the videos linked as external files. The anipose calibrations have no NWB type, so they would stay as TOML beside the NWB files or need a lab extension. That is a new conversion with its own plan, not part of this change.

---

## Request 22 — Dispatch keeps the metadata and prunes the leftovers

> so the dispatch process sets the metadata every time it runs? all that looks good
>
> are you doing NWB in a followup or was it in this PR?
>
> dispatch process will prune existing assets as a part of runtime?

> Wire both into dispatch

> ok start on followup PR while I review this one then

### What happened

- Neither tool ran in dispatch yet, and NWB was in no pull request. Both tools moved into dispatch, in a pull request that follows the one for Request 21, so that one stays as reviewed.
- `projects.json` gains `dandiset_metadata`, the repository path of a lab's metadata file. Both Talmo projects name theirs. At the start of each run dispatch checks the draft against it in the dandi image, which has the PyYAML dispatch goes without. Only a draft that differs is changed, as a recorded `metadata` step, so a run with nothing to change leaves no commit.
- `sessions.json` gains `retired`, the globs of files earlier code wrote. Both Talmo projects list the per-file sidecars of Request 21. Once the current code has converted and uploaded every session, a lazy run deletes the matching assets and records them in a `prune` step.
- A matched asset uploaded after the current code's first conversion may be its output, so it stops the deletion and fails the project. In CI, a glob matching any file of the lab's expected output fails the dispatch tests.
- NWB stays a separate piece of work, starting from a conversion plan.

---

## Request 23 — An NWB plan for the pose

> and hows the NWB stuff going

> go ahead and start to add to the stack

> Continue as set

### What happened

- NWB had not been started. "Follow-up PR" had been read as the dispatch work of Request 22.
- The new-conversion skills run only on the most capable model at the highest effort. The session ran Opus 5.5 at `xhigh`, while Fable 5.2 was offered and `max` is the highest effort. The requester chose to continue as set.
- `prompts/nwb-plan.md` drafts the conversion of the pose derivatives to NWB with `ndx-pose` 0.4.0, one file per session, on a branch stacked on the dispatch pull request. It awaits sign-off. Nothing is scaffolded yet.
- A synthetic file with the planned layout was written with `pynwb` 4.2.0 and checked. `pynwb` validation found nothing, and NWB Inspector flagged only what the metadata plan fills in.

---

## Request 24 — Keep float64, recompute nothing

> why the files so much smaller?

> ehh we should keep float64 if that is the base resolution right

> also we dont want to recompute anything thats kidn of the point

### What happened

- The NWB was smaller for three reasons. The 2D points are stored twice today, in `.slp` and `.h5`, and the NWB holds them once. The plan dropped SLAP-2M's reprojections and camera-frame 3D as recomputable. It also stored float32, as the `ndx-pose` schema names.
- float64 is kept for pose, confidence and calibration. HDMF reads the schema's float32 as a minimum: a synthetic float64 file keeps float64 and passes `pynwb` validation.
- Nothing is left out to be recomputed. SLAP-2M's camera-frame 3D and its reprojections into all eight cameras go into the NWB. By the same rule, SLEAP's instance scores, tracking scores and track occupancy go in as one `TimeSeries` per animal and camera.
- The estimate is now about 45 GB for `000643` and 20 GB for `000642` before compression, against 69 GB and 73 GB of native pose files today.

---

## Request 25 — Side cameras in, for the viewers

> side cameras can still go in as other ndx-pose streams right? and can use descriptions to explain not used for 3D and those other details?

> a big goal here is for data viewers such as neurosift to be able to show the data contents

### What happened

- The SLAP-2M side-camera tracks go into the NWB, each as its own `PoseEstimation` beside the animals' containers, read with `sleap-io` from the `.slp` that is their only file. Descriptions say they come from a separate bottom-up model, are not proofread, and are not used by the 3D.
- The plan now names its goal, a file viewers such as Neurosift can show. It adds a check of one converted session in Neurosift before the rest are converted, since whether Neurosift has a view for `MultiCameraPoseEstimation`, new in `ndx-pose` 0.4.0, could not be checked from the build sandbox. Series are chunked along time and compressed, so a remote reader can fetch a window.

---

## Request 26 — Plan approved

> Approve the plan

### What happened

- `prompts/nwb-plan.md` is approved, with the decisions of Requests 24 and 25. Its questions for the lab are now Q15 (MouseDyad-10M calibration frame) and Q16 (SLAP-2M track correspondence) in `OPEN_QUESTIONS.md`.
- Q14 there still named the removed `subject_sex` key and a cohort sex in `participants.tsv`. Both were corrected.
- The plan was then built in a session of its own, on Fable 5.2 at `max` effort, as the new-conversion skills require. It followed lab-scaffold 0.5.0 and lab-register 0.5.0, with `nwb-convert` at commit `ea2405e`. No request was made in that session.
- `code/convert_luc3d_to_bids.py` now writes one NWB file per session, in the same pass as the BIDS study, and no longer copies the 2D and 3D pose files into the derivative. Those files and their root sidecars are `retired` globs of both projects.
- Five real sessions were downloaded from `000641` and converted. Each NWB was compared with the lab's files array by array: 328 million values, all identical and all float64. All five pass `pynwb` validation and `dandi validate`. NWB Inspector, under DANDI's configuration, flags only its orientation check on side-camera tracks of one or two frames.
- What the build added to the approved plan is listed at its end, under "Amendments at implementation". The one that changes a sentence of the plan: the projects' `outputs` rule now names the NWB file, so that a runner without a manifest does not take a session published before the NWB for converted.
- Three questions were opened. Q17 asks the lab how the scores of the SLAP-2M reprojection files are computed. Q18 is for the requester: the SLAP-2M side cameras hold 16,898 short tracks, and one NWB container per track, as approved, makes the busiest file take two minutes to open. Q19 is for the requester too, and holds what Neurosift's source says it shows of these files.
- Neurosift cannot be reached from the build sandbox, so the plan's check of one converted session there is left to the requester. Its source was read instead, the `main` branch on 2026-12-13. Its object list reads the first 200 children of a group, which 46 of the 74 SLAP-2M sessions exceed. Its pose view takes a `PoseEstimation` and not a `MultiCameraPoseEstimation`. For a file on the archive it does not follow a video link that climbs out of the NWB file's folder. None of this was changed in the build, since each is part of the approved mapping.
- All 148 side-camera files were then read from `000641` once more. In every one, the largest number of tracks alive at once is the session's number of animals. That is what the alternative of Q18 rests on: 252 side-camera containers in the deposit instead of 16,898.
- Nothing was uploaded.

---

## Request 27 — What the side-camera question is

> what is the side track question

### What happened

- Q18 was explained again in plain terms. The `side` and `sideL` cameras of SLAP-2M hold short fragment tracks, not one track per mouse. The question is whether each fragment keeps a container of its own, as approved and built, or whether a camera gets as many containers as the session has mice, with the fragments placed one after another in them.
- Nothing was changed. Q18 is still the requester's to decide.

---

## Request 28 — Side-camera tracks share containers

> Switch side tracks

### What happened

- Q18 is decided. The 2D tracks of a SLAP-2M side camera no longer get a `PoseEstimation` each. They share slots, `PoseEstimation_<camera>_slot<i>`, as many as the camera has tracks alive at once. A track takes the lowest slot that is free at its first frame and keeps it to its last. The last column of `TrackScores_slot<i>_<camera>` gives the number of the track that holds each frame.
- The one MouseDyad-10M camera whose file holds 12 tracks for two animals is stored the same way, as the answer to Request 27 said it would be. Its tracks fit two slots.
- The five real sessions were converted again and compared with the lab's files. Every track sits whole in one slot at its own frames, every other value of the slots is NaN, and all 331 million values are identical and float64. All five pass `pynwb` validation and `dandi validate`. NWB Inspector, which had flagged the tracks of one or two frames, now flags nothing.
- The busiest session went from 24,002 groups to 1,256, from 371 MB to 269 MB, and from 130 s to 6 s to open in `pynwb`. `processing/behavior` has 82 children there, where it had 2,758.
- `prompts/nwb-plan.md` holds the decision and the new mapping, and Q18 moved to "Resolved" in `OPEN_QUESTIONS.md`.
- Two things were found on the way and not asked for. A finished session's arrays stayed in memory while the next was built, which doubled the peak of a run over several sessions. They are now collected first. Q16 gained a check: in three sessions, the lab's reprojection of 3D track `t` lies a few pixels from each camera's proofread 2D track `t` and far from the others, so the grouping by track number holds there.

---

## Request 29 — The 3D container and the video links stay

> Keep as approved

### What happened

- Q19 is decided. The 3D stays in `MultiCameraPoseEstimation` and the video links stay relative, as the plan has them. Today's Neurosift gives the first no pose view and does not follow the second from the archive, by its source as read on 2026-12-13.
- Nothing in the converter changed. What Neurosift's source says to expect moved from `OPEN_QUESTIONS.md` to `code/README.md`, since the requester's own look at a converted session is still to come.

---

## Request 30 — The outputs rule names the NWB

> Approve outputs rule

### What happened

- The `outputs` rule of both Talmo projects stays as built. A session counts as published once its NWB file is in the standardized dandiset. The NWB plan had said the rule would stay on `scans.tsv`, and now says what was approved.
- Nothing in `dispatch/sessions.json` changed.

---

## Request 31 — Skill fixes prepared

> Prepare skill fixes

### What happened

- The six suggestions made at the end of the build were prepared as one commit of their own, under `skills/`. `lab-scaffold` and `lab-register` went to 0.6.0 and `lab-conversion-plan` to 0.7.0, and `apm.lock.yaml` follows.
- Two of them shape what a future requester is recommended, so the pull request marks them for the requester's sign-off: the decision guide's Talmo row, and the plan step that counts a repeated unit and checks the named viewer.
- The closing procedure asks for a second go-ahead before a skill change is pushed, given once the requester has seen the pull request text. The session's stop hook requires every commit to be pushed, so the commit went to the draft pull request at once. Only the text for its description waited for the go-ahead.

---

## Request 32 — The skill changes join the pull request text

> Add PR text

### What happened

- The pull request description now names the skill changes, with the lines that say which procedure and which skill versions suggested them. Two of the changes stay marked there for the requester's sign-off.

---

## Request 33 — Both strategy-level skill edits are signed off

> Sign off both

### What happened

- The requester signed off on the two edits to `lab-conversion-plan` that shape what a future requester is recommended. The decision guide's Talmo row puts pose in one NWB file per session. A plan step counts a repeated unit over the whole deposit and checks the layout against the viewer the plan names.
- The pull request description says so. Nothing under `skills/` changed.

---

## Request 34 — A note on Neurosift for the requester

> give me personal note about neurosift

### What happened

- The requester was given a note for their own use, in the session: how to look at a converted session in Neurosift, what its source says to expect, and the two gaps that could be raised with its maintainers. The note is not part of the repository. "What to expect in Neurosift" in `code/README.md` holds the same facts.
- Nothing in the repository changed apart from this record.

---

## Request 35 — Conflicts on the pull request

> conflicts https://github.com/brain-bbqs/bbqs-ash/pull/88

### What happened

- #85 and #86 had just been merged into `main`, and GitHub had rebased this branch onto it. No conflict was left. The rebased branch held the same tree as before, sat 21 commits ahead of `main` and none behind, and a test merge into `main` was clean.
- The pull request description lost its note about the stack, which no longer exists.
