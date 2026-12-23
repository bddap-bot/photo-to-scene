# Photo to Scene

Photo to Scene turns one photograph into a Blender scene that holds up from viewpoints the photograph never saw and under lighting it never had. One model session per attempt builds the scene; the driver then renders it from new viewpoints and under new light, and a fresh critic compares those renders with the photograph. A low score sends the critic's corrections back to the builder.

## Run a reconstruction

Requirements:

- Bash 4.4 or newer, GNU coreutils, and `jq`
- Nix with `nix-shell` enabled; the driver uses it for Blender and FFmpeg
- an installed and authenticated Codex CLI, configured for the model you want to run

From the repository root, give the run its own work directory and pass one photograph:

```sh
PHOTO_TO_SCENE_ROOT="$PWD/work" ./pipeline.sh /path/to/photo.jpg
```

Set `PHOTO_TO_SCENE_BLENDER` to a Blender command to use a GPU build instead of the CPU-only `nix-shell -p blender`; Cycles uses the first GPU backend that build finds. Rerunning with the same work directory resumes after the last scored attempt; a different photograph is refused.

The outputs are:

- `work/final/scene.blend`: the best-scoring scene that rendered, images packed
- `work/final/orbit.mp4`: the camera leaves the photograph's viewpoint, swings about 30 degrees each way around the scene and returns
- `work/final/relight.mp4`: the photograph's viewpoint with the scene's own lights replaced by one light circling the scene
- `work/final/verdict.json`: the critic's score, summary and corrections for that scene
- `work/state/attempts/<n>/`: each attempt's scene, review renders and verdict; `work/state/timings.tsv` holds the seconds each step took

## Workflow

```text
photo → build scene.blend → driver renders review views → fresh critic → score ≥ 8: clips
                ↑                                                   │
                └──────────── corrections (up to 3 attempts) ───────┘
```

1. **Build.** One fresh Codex session gets the photograph and [the builder prompt](prompts/builder.md). The prompt states the goal, what the review will render, and the one fact the driver checks: `scene.blend` renders from a perspective scene camera at the photograph's viewpoint. Method is left to the model. It can preview the exact review views while it works.
2. **Review renders.** The driver packs the saved scene's images into a copy, and [`tools/views.py`](tools/views.py) renders, from the scene camera at its current frame: the photograph's view under the builder's lighting; three off-axis views, swung 30 degrees left, 30 degrees right, and 15 degrees right and raised, around a point on the view axis at 0.7 of the median depth of the view, each stopped short of any geometry between it and the original camera; and two relit views in which the builder's light objects are hidden, the world is dimmed, and a single driver light comes from the left, then the right. Light painted into surface colour stays fixed between the two relit views.
3. **Critique.** A fresh Codex session sees the photograph and the six renders and scores the scene 0 to 10 as an asset: reads as the photographed place, holds up off-axis, responds to light ([the critic prompt](prompts/critic.md), [verdict schema](verdict.schema.json)). A score of 8 passes. Below it, the next attempt starts from the best scene so far with that scene's corrections. A scene the driver cannot render, or a build that saves no new scene, scores 0 with the reason as its correction and is never chosen as best.
4. **Clips.** The best scene is rendered at 1920 pixels on its long side: a 240-frame orbit and a 180-frame relight, encoded at 30 frames per second.

Each model call is stopped after 5400 seconds for the builder or 1200 seconds for the critic, or after 1500 seconds with no output and no busy child process. A call exiting non-zero before any scene has rendered, or two consecutive calls exiting non-zero, stop the run.

## Results

[The reduction experiment](experiments/bitter-lesson-reduction/README.md) has the evidence for this design and its run on the public [Wilson House photograph](examples/wilson-house/ATTRIBUTION.md). Reports under `examples/` and `experiments/` from before it describe an earlier staged workflow.

## Known limits

The critic's score is one model's judgment from six still frames; it can miss flicker or shimmer that only shows in motion. The orbit is bounded at about 30 degrees, so the far side of a room behind the camera is never reviewed. Emissive surfaces keep glowing in the relit views.

## License

Licensed under either the Apache License, Version 2.0, or the MIT License, at your option.
