# Open questions

The questions this conversion still depends on, and where their answers
land. Numbers match the conversion plan in `prompts/initial.md`, so they
stay citable from follow-up PRs, commit messages and the `PROVISIONAL`
comments in `code/config.yaml`. Q16 and Q17 were added after the plan.

When a question is answered, quote the answer into `prompts/initial.md` as
a new request, make the code change, and move the entry to "Resolved" below
with a pointer to the change.

## Status at a glance

| # | Question | Status | Blocks |
| --- | --- | --- | --- |
| [Q5](#q5-temporal-synchronization-protocols) | Request information regarding temporal synchronization protocols | Answered by the data, awaiting lab confirmation | Video timing, ephys gaps |
| [Q7](#q7-which-digital-input-carries-the-camera-frame-trigger) | Which digital input carries the camera frame trigger? | Answered by the data, awaiting lab confirmation | Video timing |
| [Q8](#q8-channel-numbering-per-headstage) | How are channels split between the two headstages? | Deferred | Correct ephys in every file |
| [Q9](#q9-subject-and-session-metadata) | Sex, age, experimenters, institution, timezone | Deferred | DANDI-ready metadata |
| [Q10](#q10-electrodes) | Electrode type, geometry, coordinates, filtering, references | Deferred | Electrode table detail |
| [Q11](#q11-accelerometer) | Accelerometer units and real sample rate | Deferred | Accelerometer stream |
| [Q12](#q12-session-log-as-an-input) | Session log as a committed CSV, and its parsing rules | Implemented as proposed, unconfirmed | Channel map selection, notes |
| [Q14](#q14-sessions-to-exclude) | Should sessions without usable data be excluded? | Deferred, all converted | Which sessions publish |
| [Q16](#q16-investigate-video-transcoding) | Investigate video transcoding | Deferred to a follow-up | Video size and format |
| [Q17](#q17-implement-multisubject) | Implement multisubject | Deferred to a follow-up | One file linking each session's pair |

## Deferred to follow-ups

### Q8. Channel numbering per headstage

- **Ask the lab:** does the odd/even map (0 to 31) apply to each animal's
  32 channels separately? How does the `.rec` header say which nTrodes
  belong to `HS3` and which to `HS4`?
- **Current handling:** each animal's ephys is read from its own merged
  file, `<stem>.rec/<A>HS<n>/<stem>_<A>HS<n>_merged.rec`. A file holding
  exactly 32 channels is taken whole. A file holding more falls back to
  the first animal in the basename taking hardware channels 0 to 31 and
  the second 32 to 63 (`headstage_channel_ids`,
  `ecephys.channels_per_headstage` in `code/config.yaml`, marked
  `PROVISIONAL`). The first real conversion's electrode table settles which
  case applies.

### Q9. Subject and session metadata

- **Missing:** sex, age or date of birth, weight, experimenter names,
  institution where the data were collected, and timezone.
- **Current handling:** placeholders marked `PROVISIONAL` in the `session`
  and `subjects` blocks of `code/config.yaml`. Sex `U` and age `P1Y` are
  placeholders. Institution says Michigan State University, but the
  questionnaire contact is at UNC School of Medicine. Timezone is
  `America/New_York`.

### Q10. Electrodes

- **Missing:** electrode type and geometry, coordinates, impedances, the
  filtering applied, and whether channels 30 and 31 are recorded channels
  used as software references or hardware reference inputs.
- **Current handling:** locations are free text (`premotor cortex`,
  `posterior parietal cortex`), and channels 30 and 31 are flagged in the
  `reference_electrode` column. No coordinates are written.

### Q11. Accelerometer

- **Missing:** units or scale factor, and the real sample rate. The
  questionnaire says 20 kHz, while SpikeGadgets headstage sensors are
  usually interleaved at a much lower rate.
- **Follow-up work:** neo skips the headstage sensor block too, so this
  can extend the converter's own packet reader (`read_trodes_file`), which
  already reads the digital inputs for Q7. It will become
  `acquisition/HeadstageAccelerometer`.

### Q14. Sessions to exclude

29 of the 109 session-log rows have no usable-data value.

- **Ask the lab:** should those still be converted, and should anything be
  excluded outright?
- **Current handling:** every recording found is converted. Exclusions
  would go in `exclude` in `dispatch/sessions.json` or a flag in the
  session log.

### Q16. Investigate video transcoding

- **Follow-up work:** investigate video transcoding.
- **Current handling:** the AVIs are carried into the standardized
  dandiset unchanged, about 172 GB per session (Request 2).

### Q17. Implement multisubject

- **Follow-up work:** implement multisubject.
- **Current handling:** each session writes one NWB file per animal, and
  each file names its partner only in its description and notes.
- **Likely shape:** a session-level file linking the two per-animal files
  through `ndx-multisubjects`, the Sanes pattern. It can be added on top of
  the current output without redoing the ephys.

## Implemented as proposed, awaiting confirmation

### Q12. Session log as an input

The session log is the only source of the belly-up flag and the usable-data
notes.

- **Current handling:** it is committed as `code/session_log.csv`, and the
  lab sends updates by editing that file. Two parsing rules were applied on
  export: the `4/23/206` date was read as 2026-04-23, and bare times with an
  hour below 8 were read as afternoon.
- **Ask the lab:** confirm both parsing rules.

## Answered by the data, awaiting lab confirmation

Both are asked on [issue #62](https://github.com/brain-bbqs/bbqs-ash/issues/62).

### Q5. Temporal synchronization protocols

- **Ask the lab:** request information regarding temporal synchronization
  protocols.
- **What the data show:** Trodes stamps every packet with a 20 kHz count.
  The base station header gives the count at creation
  (`timestampAtCreation`) and its wall-clock time (`systemTimeAtCreation`).
  The merged files start 276 to 579 s after that count, each animal's at a
  slightly different timestamp, and skip or repeat a few timestamps.
  Session_2 of 04.28 skips one sample and repeats one about 100 ms later,
  hundreds of times per file. 03.26 is missing 257 and 1866 samples.
- **Current handling:** every time is seconds from `timestampAtCreation`,
  which is `session_start_time`. The ephys keeps each merged file's own
  timestamps, gaps unfilled and repeats kept (see "Timing" in
  `code/README.md`).
- **Still to confirm:** what causes the gaps and repeats, wireless packet
  loss or the datalogger merge, and whether they should be filled.

### Q7. Which digital input carries the camera frame trigger?

The lab says one digital input pulses once per camera frame, with all five
cameras triggered together.

- **What the data show:** `Controller_Din1` is the only input that toggles.
  It pulses at about 29.956 Hz (33.38 ms apart, about 1.05 ms wide) with no
  gaps. On 03.26 it pulses 38922 times for 38922 frames per camera. On
  04.28 it pulses 57509 times for 57506 frames. On 04.28 Session_2 it pulses
  37264 times for 37137 to 37142 frames, differing per camera.
- **Current handling:** frame k of every camera takes the time of rising
  edge k of `Controller_Din1` in the base station file (`video.sync` in
  `code/config.yaml`). Extra pulses at the end are dropped with a warning.
  A video with fewer pulses than frames keeps a provisional start.
- **Ask the lab:** confirm `Controller_Din1` and exposure on the rising
  edge. Were frames dropped where a camera has fewer frames than pulses, or
  did the cameras stop at different times? Does SpinView log dropped
  frames? Is each camera's frame 0 the first pulse?

## Resolved

| # | Question | Answer | Where |
| --- | --- | --- | --- |
| Q2 | Flat or nested lab layout | Nested, `labs/zhang/ferret-hyperscanning/` | Request 2 in `prompts/initial.md` |
| Q3 | Data standard | NWB, one file per subject per session, DANDI layout | Request 2 |
| Q4 | Video handling | Keep the AVIs unchanged as external files, transcode later | Request 2 |
| Q13 | Layout of days with two recordings of one pair | Each recording sits with its own `Videos/` in a `Session_1/`, `Session_2/` (or `Session1/`, `Session2/`) folder of the date folder, 22 recordings over 11 days. `batch_convert.discover_recordings` reads them | Request 13 |
| Q15 | Calibration videos in the NWB or as plain assets? | In a separate NWB per recording, as a session of the host animal (`<label>calibration`), unsynchronized since no pulses were recorded | Request 15 |
