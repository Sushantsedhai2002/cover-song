# Singing conversion from a spoken voice reference

Research checked 2026-12-07. Scope: a user speaks for 10–15 seconds, chooses among ten fixed songs, and receives a ten-second sung clip. The reported failure is that output sounded like reading text rather than singing; this note does not establish its cause. No implementation changes, GPU experiments, or listening evaluation were performed.

## What the product needs

There are two different inputs: the **source performance** supplies sung lyrics, melody, timing, and expression; the **target reference** supplies the user's vocal identity. The user need not provide the performance. For a fixed song catalog, the source can be a prepared vocal stem. This is singing voice conversion (SVC), distinct from giving an ordinary text-to-speech model lyrics and expecting a known melody. Everyone-Can-Sing explicitly separates voice identity from musical performance and demonstrates SVC with spoken target references. [Paper](https://arxiv.org/html/2501.13870v1), [author demos](https://everyone-can-sing.github.io/).

**Feasible as a model capability does not mean proven reliable for every 10–15-second phone recording.** The appropriate next step is a controlled comparison on the actual users and ten clips, preserving spoken onboarding. Requiring users to sing would change the product requirement.

## Seed-VC: supported workflow, limited evidence

The upstream README explicitly advertises zero-shot conversion from 1–30 seconds of reference speech. Its designated singing model is the 44.1 kHz, 200M-parameter model; `f0-condition=True` selects it and conditions output on source pitch. The CLI recommendation is 30–50 diffusion steps for singing, with automatic target-pitch adjustment normally disabled. The newer V2 is listed for voice/accent conversion; it is not documented as the replacement singing model. The repository is archived. [Upstream README](https://github.com/Plachtaa/seed-vc).

The SVC interface clips references to 25 seconds and chunks source audio when source plus reference exceeds 30 seconds. Its examples pair song vocals with target reference files. These are implementation details, not a guarantee about arbitrary short speech. [SVC interface source](https://github.com/Plachtaa/seed-vc/blob/main/app_svc.py).

The published SVC evaluation uses M4Singer source material and four target voices, one random prompt per target. It reports pitch, intelligibility, embedding similarity, and predicted quality metrics against per-target RVC models. It does not establish a representative phone-recording, 10–15-second spoken-onboarding success rate. Speech-conversion results elsewhere in the same file must not be substituted for that missing experiment. [Author evaluation](https://github.com/Plachtaa/seed-vc/blob/main/EVAL.md).

Read-only inspection of this repository found the intended input mapping already present: [cover.py](../../cover.py) builds jobs with the song's mono stem as `source` and the user's reference as `target`; [vc_batch.py](../../vc_batch.py) sets `f0_condition=True`, `auto_f0_adjust=False`, and defaults to 30 steps. This does not prove which path produced the reported output. It does rule out declaring that the website simply forgot to enable F0 based on its current source alone.

## Evidence and alternatives

| System | Evidence relevant to spoken onboarding | Availability and practical interpretation |
| --- | --- | --- |
| Everyone-Can-Sing | Explicitly studies a five-second speech reference, jointly trained speech/singing models, and independently controlled performance attributes. The author page provides speech-versus-singing reference comparisons. | Strong direct research evidence for the desired interaction. No deployable model code or checkpoint was linked on the author pages inspected; treat it as research evidence, not an available replacement. [Paper](https://arxiv.org/html/2501.13870v1), [project](https://everyone-can-sing.github.io/), [author page](https://www.shuqid.net/zero-shot-singing-synthesis). |
| YingMusic-SVC | Builds on Seed-VC and addresses harmony contamination, pitch errors, and singing fidelity. Author evaluations compare against Seed-VC and FreeSVC on clean and imperfect song stems. I did not find a separately reported short-spoken-reference benchmark in the inspected paper. | Released inference code and weights make it a relevant experimental candidate; improved singing results do not establish better spoken-reference identity. [Paper](https://arxiv.org/html/2512.04793v1), [code](https://github.com/GiantAILab/YingMusic-SVC), [weights](https://huggingface.co/GiantAILab/YingMusic-SVC/tree/main). |
| Vevo1.5 / Vevo2 | Joint speech/singing models separate timbre from content/style. Vevo2 documents FM-only conversion that preserves source style; AR+FM can change style too. For this product, the singing performance should supply style and melody, and speech should supply timbre. | Both have released inference code and weights. Vevo2 is now released; statements that it is only a paper are outdated. They are candidates to measure, not established winners on this onboarding task. [Vevo1.5 code](https://github.com/open-mmlab/Amphion/blob/main/models/svc/vevosing/README.md), [Vevo2 code](https://github.com/open-mmlab/Amphion/blob/main/models/svc/vevo2/README.md), [Vevo2 task explanation](https://versasinger.github.io/). |
| ByteDance Seed-Music | Section 4.4 explicitly describes a no-singing-required system accepting a short speech reference. It identifies wider singing pitch range and varied vocal techniques as challenges, and says matched vocal/language conditions work best. | Evidence that the desired interaction is possible. This is ByteDance's Seed-Music, a different system from Plachtaa's Seed-VC. The inspected report provides demos, not a self-hostable replacement or a verified current API offering. [First-party report, §4.4](https://lf3-static.bytednsdoc.com/obj/eden-cn/zeeh7lpqbps/Seed-Music.pdf). |
| Kits Instant Voice Cloning | Kits describes zero-shot SVC with 15–30 seconds of reference audio, a singing-specific vocoder, and curated studio vocals. That page does not explicitly establish quality from an arbitrary ten-second spoken recording. | Useful hosted comparison if its current product accepts the required spoken input. Its marketing quality claims are vendor claims, not an independent comparison with this app. Fifteen seconds overlaps the allowed onboarding length; do not infer support at ten seconds. [First-party research](https://www.kits.ai/research/instant-voice-cloning). |

The Vevo2 FM entry point takes separate `src_wav_path` and `timbre_ref_wav_path`; the published example is singer-to-singer. The architecture supports separating these roles, but the provided example alone does not prove reliable speech-to-singing voice identity. Automatic source pitch shifting is enabled in the example, so key preservation needs explicit evaluation too. [Inference source](https://github.com/open-mmlab/Amphion/blob/main/models/svc/vevo2/infer_vevo2_fm.py).

Kits' current instant-cloning product page specifies 30 seconds of clean, monophonic vocals, despite the earlier research page's 15–30-second description. Treat its current documented onboarding as outside this product's 10–15-second limit unless direct testing or provider confirmation establishes otherwise. [Product requirements](https://www.kits.ai/tools/instant-voice-cloning).

Everyone-Can-Sing's pitch-adjustment ablation reports a tradeoff: matching pitch ranges can improve similarity, but lowering the song toward normal speaking range can sound unnaturally low. Preserve the melodic contour and evaluate key choices rather than treating the speech reference's median pitch as the user's singing range. This is an evaluation recommendation, not a diagnosis of this project's output. [Paper, §III-B2](https://arxiv.org/html/2501.13870v1).

## Zero-shot and per-user training are different products

Zero-shot means the pretrained system conditions on a new user's reference at inference; it does not require training a separate model for each user. Seed-VC also offers optional fine-tuning, claiming improved target similarity with a possible intelligibility tradeoff. That is an additional workflow, not evidence that a ten-second sample will become reliable after training. [Seed-VC training instructions](https://github.com/Plachtaa/seed-vc#training%EF%B8%8F).

RVC's official project centers on training a voice model and recommends at least ten minutes of low-noise speech data. That onboarding differs substantially from the requested 10–15 seconds. A pre-existing RVC model of a singer also cannot represent an arbitrary new user. [RVC project](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI).

## Code licenses and checkpoint licenses

Record both separately before choosing a deployment candidate. These are the projects' published labels, not a legal interpretation of this application:

| Artifact | Published license |
| --- | --- |
| Seed-VC repository / official weights | GPL-3.0 / GPL-3.0. [Code](https://github.com/Plachtaa/seed-vc), [model card](https://huggingface.co/Plachta/Seed-VC). |
| YingMusic-SVC repository / official weights | MIT / CC-BY-NC-4.0. Its MIT code label must not be used as the weights' license. [Code](https://github.com/GiantAILab/YingMusic-SVC), [model card](https://huggingface.co/GiantAILab/YingMusic-SVC). |
| Vevo1.5 source / official weights | Source file declares MIT; model card specifies CC-BY-NC-ND-4.0. [Source](https://github.com/open-mmlab/Amphion/blob/main/models/svc/vevosing/infer_vevosing_fm.py), [model card](https://huggingface.co/Amphion/Vevo1.5). |
| Vevo2 official weights | CC-BY-NC-ND-4.0. [Model card](https://huggingface.co/RMSnow/Vevo2). |

Consequently, YingMusic and Vevo should not be presented as uncomplicated commercial deployment substitutions. Their released weights have noncommercial labels; the commercial path would need appropriate terms from their owners. Dependencies and auxiliary model artifacts also have their own terms.

## Recommended independent comparison

This is a proposed evaluation, not work already performed:

1. Keep the user contract: collect ordinary speech for 10 and 15 seconds. Use consenting speakers with different pitch ranges and the intended languages. Do not require singing.
2. Prepare and listen to the ten fixed vocal excerpts once. Include representative difficult passages; retain both isolated vocals and the final mixes for listening. A damaged stem can confound conversion quality.
3. Compare the existing 44.1 kHz Seed-VC baseline with YingMusic-SVC and Vevo FM-only conversion where the terms permit the experiment. Keep source, reference, output key, and duration consistent. Check any automatic pitch shifting deliberately.
4. Score distinct outcomes: does it sound sung; does melody and rhythm follow the original; are lyrics intelligible; does it resemble the user; are there artifacts? Use blind listening by the user and people who know their voice, plus independent listeners for musical quality. Report failures, not just chosen best demos.
5. Measure actual GPU peak memory, cold start, warm inference time, and total successful-job cost. Ten fixed songs allow source separation and reusable song preparation to be cached. User-conditioned conversion remains per-user work. Report these measurements before selecting GPU size or claiming cost per clip.

The papers and model cards inspected do not provide a shared, independent benchmark of all these candidates on this exact product. Author demonstrations and author-reported comparisons establish plausibility and guide candidate selection; they do not establish a winner or explain the friend's reading-like output.
