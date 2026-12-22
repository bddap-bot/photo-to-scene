# Reducing the workflow to what a current model still needs

## Question

The staged workflow (floorplan, blockout, identification, per-object detail, footprint-tier reviews, integration, materials) was designed for models that lost the floorplan and misidentified objects in a single context. Does a current model still need those stages, and what must the workflow still supply?

## Evidence

All runs used gpt-6.3-astra through Codex CLI 0.177.4.

### The staged workflow on a private test scene

The workflow at `ea6e2c3` ran at high reasoning effort under a twelve-hour cap. It stopped at 11 h 38 min with the medium footprint tier done and no small objects, integration, materials or final score. Its attempt ledger:

| Stage | Calls | Time | Share |
|---|---:|---:|---:|
| Floorplan | 1 | 8 min | 1 % |
| Blockout, including 4 repair rebuilds requested by later stages | 7 | 34 min | 5 % |
| Identification and rechecks | 5 | 33 min | 5 % |
| Per-object detail, 65 objects | 93 | 9 h 12 min | 79 % |
| Footprint-tier reviews, including one 35-minute timeout | 5 | 1 h 07 min | 10 % |

Where the time earned something:

- Floorplan and blockout were cheap and fixed the camera and layout; the camera and furniture placement were the strongest part of the final frame.
- Per-object detail took four fifths of the run. Of 61 objects with a scored first attempt, 57 passed (8 or more) on it. The 24 objects that were rebuilt spent 2 h 42 min; 20 of the 22 with a numeric first score moved by at most one point on their own critic's scale.
- The room-level picture did not measurably improve on the critic's scale: the neutral-primitive blockout composition scored 9/10, and the cumulative composition with 59 detailed objects also scored 9/10.
- Nothing in the run checked the scene from a new viewpoint or under new light. Its acceptance check was a match at the photograph's viewpoint.

### The same model without the workflow

Four further runs gave the model the photograph and the goal (a relightable asset that holds up from new viewpoints, delivered with an orbit clip and a relit clip) and no prescribed stages: on the private test scene, once from scratch and once with earlier attempts as references; on the public Wilson House photograph, the same pair.

| Run | Modelling and checks | Rendering its own 2560 × 1440 clips |
|---|---:|---:|
| Private scene, from scratch | 26 min | 5 h 20 min |
| Private scene, with references | 5 min of edits | 7 h 8 min |
| Public scene, from scratch | 14 min | 4 h 51 min |
| Public scene, with references | 6 min of edits | 6 h 43 min |

What it got right alone, once the goal was stated: a fitted camera; the layout; a closed room shell with inferred hidden walls, doors and furniture backs; every object as its own geometry (scenes of 1,294 to 3,764 Blender objects); light-responsive materials with generated textures and no photograph projected onto geometry (the one exception is a framed portrait used as the painting's own image). Two earlier runs on the private scene, not tabled, whose brief asked only for a match at the photograph's viewpoint, met it by projecting the photograph onto their shapes; stating the goal removed that.

What it still got wrong against the goal, as each run's own report and its fresh image reviewers described: upholstery that reads as wood and an upholstery colour too orange; repeated carved motifs; simplified or stylised small objects; a dark seam beside a mantel; a window grid sharper than the photograph; and camera paths it chose itself, which cropped the painting and let a foreground chair fill the frame. Each run found these in its own clips after rendering them and delivered without fixing them; a critic that sees new viewpoints and new light before delivery, and sends corrections back, is what was missing.

## Design

Stages that only did what the model now does alone are deleted: floorplan, blockout, identification, per-object detail and its tier reviews, integration, the materials stage, the spatial contracts and their gates, and GOTO routing between stages.

What the workflow still supplies is what the unprescribed runs lacked:

1. **The goal, stated as facts.** The builder prompt says what the scene is for and what the driver will render, with one checked fact (the scene renders from a perspective camera at the photograph's viewpoint) and its recourse; the driver packs images itself. Method is left to the model.
2. **An independent off-axis and relight check.** The driver, not the builder, renders three off-axis views and two relit views with the builder's lights replaced. Painted-in light shows as light that does not move between the relit pair.
3. **A fresh critic loop.** A new session scores the six renders against the photograph as an asset; below 8, the next build starts from the best scene with its corrections, up to three attempts.
4. **Clips of the result.** The driver renders a 1920-pixel orbit clip and a relit clip of the best scene.

Acceptance moves from "matches at the photograph's viewpoint" to "holds up from new viewpoints and under new light."

## Method

One run of `pipeline.sh` on the public Wilson House photograph (`examples/wilson-house/source.jpg`), gpt-6.3-astra at medium reasoning effort (the four unprescribed runs above also ran at medium; the staged run at high), Blender 5.0.1 with Cycles on one GPU, wall clock from launch to the encoded clips. The clips and the scene stay outside the repository; frames from them are added here.

## Result

Workflow `44738be`, one run, 16 h 04 min from launch to the encoded clips.

| Step | Time | Outcome |
|---|---:|---|
| Build 1 | 22 min | |
| Review renders 1 (6 stills, 1280 px) | 9 min | |
| Critic 1 | 29 s | 7/10 |
| Build 2, from build 1 with its corrections | 17 min | |
| Review renders 2 | 22 min | |
| Critic 2 | 29 s | 8/10, passed |
| Orbit and relight clips (420 frames, 1920 × 1520, 64 samples) | 14 h 53 min | |

The accepted scene took 71 minutes. Clip rendering took the rest: a median of 125 s per frame on one shared RTX 2080 whose other work repeatedly paused it.

![Photograph and orbit frames 0, 60 and 180](orbit-frames.png)

![Relight frames 0, 45, 90 and 135 from the fixed photograph camera](relight-frames.png)

Frame 0 matches the photograph's viewpoint. The logged camera swings 30 degrees each way, and the sampled frames show no holes, missing backs or floating objects. In the relight clip the logged camera position is constant while shading and cast shadows move.

The sheer curtains look white in every relit frame, so they were measured: the mean linear luminance of one patch of them (180 × 250 px at +1650+420) runs 0.31, 0.43, 0.75 and 0.41 in relight frames 0, 45, 90 and 135, and 0.31 against 0.76 in the two relit review views. Their material has zero emission. They respond to the light.

What is still wrong:

- The rug's field is one small repeated motif where the photograph has a varied one, and the sheers show a square grid where the photograph has fine lace.
- The drapes are red where the photograph's are burnt orange.
- A strip of sheer hangs outside the right-hand drape, visible in orbit frame 180.
- The passing critic also names simplified furniture and ornament, and a brighter, cleaner finish than the photograph.

Against the earlier staged runs on this photograph, the reduced workflow reached an accepted, complete scene in 71 minutes, where the last staged rerun ran 28 h 31 min end to end to a 7/10 materials score ([report](../../examples/wilson-house/rerun-4/report.md)), and it now verifies new viewpoints and new light, which the staged workflow never checked. The two scores come from different critic prompts and are not on one scale. Clip rendering is the remaining cost: it dominates the wall clock.
