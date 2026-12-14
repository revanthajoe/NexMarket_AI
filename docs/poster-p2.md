# P2 poster art direction

The P0 compositor measures shaped copy, logos, and footers, but the generator used to request the image before those measurements existed. The Qwen design spec and generic SDXL template could add competing scene and placement cues. P1 established that more steps sharpen a wrong scene, that a prompt can improve square and fail in portrait, and that the current adapter does not repair missing copy space. The existing brand kit also had separate cutouts and photos, but the dynamic renderer used only cutouts.

P2 is an opt-in experiment. The existing production path, sampler, step count, and adapter selection remain the default. The P2 path uses deterministic category rules, the same compositor geometry for planning and rendering, and explicit source asset roles. No database migration is required.
