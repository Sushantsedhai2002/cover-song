# Voice quality observations

This file records what we tried to make covers sound better, what went wrong, what caused it, and what we decided. Read it before changing the pipeline, so an idea that already failed is not tried again by accident.

Each entry gives the symptom, the measured cause, the action and the status. Times like `2:29` are positions in the song.

Last updated: 2026-12-07.

## Current setup

| Step | Setting in use | Why |
|---|---|---|
| Voice conversion | Seed-VC, 44.1 kHz singing model, f0-conditioned, zero-shot. 30 steps, CFG 0.7 | SaMoye-SVC was tried and removed (entry 7). |
| Vocal input to Seed-VC | `--vocal-source lead`: BS-RoFormer vocals, then karaoke split, then dereverb | The full vocal stem sounded robotic where backing vocals overlap (entry 8). |
| Backing vocals | `--backing drop` | This is the default. It loses lines on some songs (entry 9, open). |
| Octave | One whole-octave shift for the whole song, plus a separate shift for a duet partner | Per-phrase shifts were reverted (entry 5). |
| Level | `--level-match envelope` | Entry 2. |
| Reverb | 0.25 | The dereverbed lead is dry, so some reverb is added back. |

The web worker (`worker/core.py`) runs `cover.py --vocal-source lead`. Before 2026-12-07 it used `--vocal-source full --reverb 0`.

Reference covers kept in `output/` for listening:

- `bardali__ONLY_YOU.mp3`
- `mayale--ZZZ.mp3`
- `nidari__runtime.mp3`
- `sushant_aparibhasit_reverted.mp3`
- `sushant_aparibhasit_lead.mp3`

## Findings

### 1. A spoken reference makes the cover sound like reading (2026-12-06)

- **Symptom:** when the user reads or speaks the reference, the cover sounds like talking, not singing.
- **Cause:** timbre, melody and octave were all fine with speech. The delivery was the problem: speech has short voiced runs and constant pitch glides, and Seed-VC copies some of that.
- **Action:** `cover.py` warns when the reference looks like speech (mean voiced run < 0.6 s and pitch wobble > 0.3 semitones). Lower CFG and a 4-minute per-user fine-tune were tried, and neither fixed it.
- **Status:** product decision: ask users to **sing** 10–20 s. A sung reference works well. Background research is in `docs/research/speech-reference-singing-conversion.md`.

### 2. Music overpowered the voice in later sections (2026-12-06)

- **Symptom:** the voice was fine at the start but buried under the music later in the song.
- **Cause:** one global gain was used for the whole converted vocal, but the original singer gets louder and softer across the song.
- **Action:** `--level-match envelope` (now the default). The converted vocal follows the loudness of the original vocal over time, capped at +12 dB.
- **Status:** fixed. See entry 9 for a side effect: the envelope can boost faint leftover sound.

### 3. Continuous pitch shifting goes off-key (2026-12-06)

- **Symptom:** Seed-VC's `--auto-f0-adjust` sounded out of tune against the music.
- **Cause:** it shifts the voice by any amount, for example +3.4 semitones, but the instrumental is not shifted, so voice and music end up in different keys.
- **Action:** shift only by whole octaves (±12 semitones), or use `--transpose` to shift voice and music together.
- **Status:** rule in place. Never use a non-octave shift without shifting the music too.

### 4. Duets: the partner's higher lines (2026-12-06)

- **Symptom:** in duets (Bardali), the higher-voiced partner's lines were out of the user's range.
- **Cause:** one shift cannot fit two singers who are far apart.
- **Action:** phrases with median pitch above 230 Hz are treated as the other singer and get their own octave shift (`--duet convert`), or stay in the original voice (`--duet keep`). A speaker-similarity check (above 0.65 means the same person) stops a solo singer's high notes from being treated as a duet.
- **Status:** in place.

### 5. Per-phrase octave planning made the intro too deep (2026-12-07, reverted)

- **Background:** "What Makes You Beautiful" has verses at ~170–190 Hz and choruses at ~330 Hz, and the user sang at 146 Hz. A single −12 shift put the verses at ~90 Hz, which sounded very deep.
- **What we tried:** a planner that picked a shift for each phrase (−24 to +24) using a Viterbi path.
- **What went wrong on Aparibhasit:** the reference is at 154 Hz and the singer at 208 Hz, so a single shift of 0 was right. But the intro (0:07–0:38) is sung higher (~243 Hz). The planner dropped it an octave to ~121 Hz, far below the user's voice, so it sounded unnaturally deep. It also moved 2:58–3:04 **up** an octave. The voice jumped between octaves within one song.
- **Cause:** the planner aimed every phrase at the reference's median pitch. A phrase sung 6–8 semitones above the user's median is still singable, but the planner treated it as "too high" and dropped a whole octave.
- **Action:** reverted to one song-wide shift. After the revert, Aparibhasit used 0 throughout, and the intro measured 240 Hz against 243 Hz in the original.
- **Status:** reverted. The verse/chorus problem from "What Makes You Beautiful" is still open. If tried again, the planner needs a much stronger bias toward the song-wide shift. It should only shift a section when it is clearly out of range, and never shift above the original.

### 6. The new way of joining conversions (2026-12-07, reverted)

- **What it was:** each octave version was scaled by its own whole-song loudness, then the versions were cut together at the midpoints of the gaps between phrases.
- **Risk:** a section's loudness could differ from its neighbours, and a switch could be heard where a gap held a breath or reverb tail.
- **Status:** reverted together with entry 5, back to the original way of joining main and duet-partner parts. It did not cause the later problems in entries 8 and 9.

### 7. SaMoye-SVC as a second engine (2026-12-07, removed)

- **What we tried:** SaMoye-SVC as an alternative to Seed-VC (Nidari, Maya Le, Diwas, Aparibhasit).
- **Result:** after listening, the user decided not to keep it.
- **Status:** removed completely: the 11 GB model folder, `samoye_batch.py`, and `--engine` / `VC_ENGINE`. Seed-VC is the only engine.

### 8. The full vocal stem sounded robotic where backing vocals overlap (2026-12-07)

- **Symptom:** Aparibhasit sounded good, except 0:44–0:46 and 2:29–2:44, which sounded robotic, off-key or "not good".
- **Measurement:** for each second we measured how clearly one melody can be heard (pYIN voicing probability: 0 = unclear, 1 = clear).
  - Good sections: 0.6–0.99.
  - Bad sections: 0.01–0.35.
  - In the bad sections the cover landed 1–2.4 semitones off the original note, and at 2:34 and 2:42 it invented notes.
- **Cause:** `--vocal-source full` sends all vocals to Seed-VC, including harmonies and doubles stacked on the lead. Seed-VC makes one voice from whatever it gets. With several voices at once it has to guess the note, which sounds robotic and off-key.
- **Check:** after the lead/backing split, the same seconds measured clear again: 0:44–0:46 went from 0.09–0.13 to 0.73–0.77, and 2:29–2:32 from 0.05–0.23 to 0.61–0.89.
- **Action:** the web worker now uses `--vocal-source lead`.
- **Status:** done. Commit `5e60cc6`.

### 9. The lead split drops whole lines, and leftovers sound like crying (2026-12-07, open)

- **Symptom:** with `--vocal-source lead`, words vanish after 2:28 on Aparibhasit. 2:58–3:31 is silent, including "bhrama" at 3:00, and there is a crying sound at 3:14.
- **Cause of the missing lines:** the karaoke model decides lead or backing mostly by **stereo position**. From about 2:30 the producer spread the main singer wide in stereo (double-tracked).
  - Side/mid level of the original vocal: −13.8 dB in the good part (2:15–2:27); −3.2 dB in the dropped part (2:58–3:19).
  - So the main singer was labelled "backing" and dropped: 45 of 234 sung seconds.
  - Dropped stretches: 2:34–2:40, 2:50–2:53, 2:58–3:31, 3:45–3:47 and 4:01–4:02.
  - The same thing happened on "What Makes You Beautiful" after about 0:27.
- **Cause of the crying:** where the lead is almost empty (~−46 to −51 dB of leftover sound), Seed-VC still turns that faint sound into a "voice". The result came out ~27 dB louder than its input, then was mixed at singing level.
- **Status:** open. Candidate fixes, best first:
  1. **Fill gaps from the full stem.** Where the lead is silent but the full vocal has singing, use the full stem for those seconds only. People making AI covers do this by hand in a DAW. The detection is already proven (see the method below).
  2. **Don't boost near-silence.** Do not raise the converted vocal where the lead input is near-silent, so leftovers are never turned into a loud "voice".
  3. **Mono-fold before the karaoke split.** Sum left and right, so a double-tracked lead sits in the centre and should stay "lead". Cheap to test.
  4. **A better lead/backing model.** Newer karaoke or ensemble models rely more on timbre than on stereo position. Needs testing on this song.
  5. **`--backing convert` or `--backing keep`.** Fills the gaps with the user's voice or with the original singer. Harmony sections may sound stacked.
  6. **YingMusic-SVC.** A Seed-VC derivative aimed at harmony contamination and pitch errors (see the research note). A candidate if stacked vocals remain a problem.

### 10. Does Seed-VC work better on English songs? (2026-12-07, untested)

- **Hypothesis:** probably somewhat better. Seed-VC reads the lyrics through Whisper's encoder, which was trained mostly on English and has little Nepali. Seed-VC's own training data was mostly English and Chinese. Nepali syllables may come out slightly blurred, especially fast lines.
- **Against it:** timbre comes from the reference and melody from the pitch track, and neither depends on language. Bardali sounded fine. Our English test failed because of the octave (entry 5), not language.
- **To test:** one English and one Nepali song, with the same reference and settings, comparing how clear the words are. If language turns out to matter, the fix is fine-tuning Seed-VC on Nepali singing, not changing the pipeline.

## How to diagnose a bad section

These checks found the causes above in minutes. Run them on the cached stems in `work/<song_id>/`.

1. **Octave and pitch:** the run log prints `reference: ... median f0` and `main singer ... Hz -> shift`. Compare the median pitch of the cover with the original in the bad seconds. A difference of ~12 semitones means a wrong octave.
2. **Is the input one clear voice?** Compute the mean pYIN voicing probability per second (`librosa.pyin`, 16 kHz, hop 320) on the conversion input. Above ~0.6 is clean. Below ~0.3 means stacked voices, breathy or spoken delivery, or effects, and Seed-VC will guess.
3. **Did the split lose singing?** Compare loudness per second of the full vocal (`sep1/*(Vocals)*`), the lead (`lead_mono.wav`) and the backing (`sep2/*(Instrumental)*`). Full vocal above −35 dB with lead below −40 dB means the line was dropped.
4. **Why was it dropped?** Stereo width of the full vocal: 20·log10(RMS(L−R) / RMS(L+R)). Near −14 dB is a centred lead. Near −3 dB is wide, and the karaoke model will call it backing.
5. **Listen to the input, not just the output:** cut the same seconds from the original vocal and from `runs/<run>/vocals_dry.wav`. If the input already sounds messy, the fix belongs before Seed-VC.

## Rules learned

- Change one thing per test run, and save each output under a new name so it can be compared.
- Shift pitch only by whole octaves unless the music is shifted too.
- One shift for the whole song is safer than per-phrase shifts.
- Clean input matters more than model settings. Most "bad voice" sections were caused by what went into Seed-VC.
- Keep an engine or feature only if listening proves it better. Measurements explain problems, but the user's ears decide.
