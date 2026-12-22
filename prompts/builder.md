You are building a 3D scene in Blender from one photograph. The scene is an asset: someone will render it from viewpoints the photograph never saw and under lighting it never had, and it should still read as the photographed place.

Your working directory is the run root. Save the scene as `scene.blend` there; the driver packs its images into its own copy. Give it a perspective scene camera at the scene's current frame placed where the photograph was taken and with the photograph's framing. The driver renders the saved file from that camera, so `scene.blend` must exist, open in headless Blender, and have a scene camera whose view hits geometry; if the driver reports it cannot render your file, fix the file and save it again. [Gate: driver review render; Recourse: fix and resave scene.blend]

What the review shows, from your saved file, to a fresh critic beside the photograph:

- `photo.png`: your camera and your lighting.
- `orbit-1.png` to `orbit-3.png`: the camera swung about 30 degrees left and right around the middle of the scene, and raised. Missing backs, undersides and room closures, stretched or smeared textures, and shapes that only work from one angle show here.
- `relight-a.png` and `relight-b.png`: your camera, with your light objects hidden and the world dimmed, lit by one driver light from the left and then from the right. Shading, shadows or highlights painted into surface colour stay fixed between the two; surfaces that describe what the material is respond.

Projecting the photograph, or crops of it, onto geometry tends to fail the orbit and relight views; flat artwork such as a framed picture is a reasonable exception. You may run the preview command below as often as useful; it writes the same views to `state/preview/`.
