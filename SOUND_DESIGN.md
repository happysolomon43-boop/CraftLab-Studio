# Sound Design

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Direct sound through the authorized mode, source, clock and installed tools; see Showrunner §11, [Media Preparation](MEDIA_PREPARATION.md), [System Tools](SYSTEM_TOOLS.md) and [Editorial](EDITORIAL.md) for exact commands and contracts.

## Dramatic listening

For each important moment decide what the audience must hear, whose auditory perspective governs it, and what should recede. Let sound establish offscreen action, distance, anticipation, memory or interruption before the picture confirms it. Choose voice, foley, ambience, room tone, music or deliberate silence by purpose, not layer count. Maintain continuity where the location persists; a hard sonic break can express a change. In faithful reference, preserve the first source stream and timing; listen and analyze only. No new narration, cues, bridges, music, ambience or caption overlays.

## Dialogue and narration

Direct the speaker's intention, addressee, phrasing, emphasis, hesitation and restraint before generating or recording the authorized exact words. Compare delivery for a key line when it matters; do not rely on pitch processing to invent acting. Retain voice identity. Prepare and finalize all permitted edits and stem offsets before alignment; align the actual final speech, never guessed timestamps. Let pauses carry thought. Direct listener reactions and visible speaker visemes to that clock, not to the narrator by default.

## Foley, ambience and perspective

Choose contact sounds for actual material, force, scale and distance; a door closed gently differs from a slam. Synchronize direct physical cues to the contact frame, and avoid double foley from automatic and authored routes. Use an installed `sound_assets` name with the supported `sound_cues` fields (`frame`, `name`, `gain`, `reason`) in script/hybrid. Establish the environment with a coherent bed or meaningful absence; maintain perspective and room character across cuts. Use authorized local stems and supported gain/pan/acoustic tools to emphasize attention or distance. A centered narrator, offscreen source or subjective viewpoint need not follow screen position. Do not claim unsupported binaural or acoustic simulation.

## Silence, music and transitions

Use reduced layers, room tone or true silence according to the dramatic moment; do not mute necessary information. Music is optional and defaults to none. If authorized, choose a motif or texture whose entry, recurrence, contrast and exit serve the narrative; avoid constant underscoring or redundant emotional labels. Use `sound_design` and its documented enums; no unregistered assets. Choose an overlap when continuity or anticipation matters and a hard cut for a meaningful interruption. `audio_bridges` use installed WAV stems or registered audio with exact 48 kHz sample positions; they cannot arbitrarily rearrange protected narration or source audio. Author permissible dialogue timing upstream and realign instead.

## Mix and review

Set the intended foreground, then balance other layers; protect intelligible required speech, not universal speech dominance. Start with a restrained gain/pan choice, inspect masking and clipping, and adjust actual stems upstream. Leave headroom; measure loudness on the encoded preview without reprocessing the verified master. Listen through the full transition, reaction and adjacent beats, including quiet passages. Check contact sync, intentional asynchronous cues, identity, spatial perspective, silence and bridge placement against actual timecodes. Reference review verifies decoded-audio identity and visual sync. Do not fabricate listening evidence.

Example: an unseen car approaches during a conversation. An authorized offscreen cue may establish it before the actor looks; a held frame and reduced competing sound can clarify the response. A faithful recreation instead retains the original soundtrack and matches the observed response. An intimate confession may require only voice and room tone. Compare treatments on what the audience learns and feels, not on the number of stems.
