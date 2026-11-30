# Compact scene and audio sources

The scene YAML, dialogue JSON and reference mapping are the original portable
SAASR Gaia2 configurations used by REAL-Bench. The 100 selected task families
are recorded in `manifest.json`. Derived task IDs map to their parent family's
scene. No generated evaluation runs or model weights are included.

## Renderer

SAASR Pro / SA-ASR Sim contributors; Apache License 2.0.
Source: https://github.com/AsukaArcueid/saasr-pro, base revision `b432559`, with
the continuous worker modifications documented in `../../renderer/NOTICE.md`.

## CSTR VCTK Corpus 0.80 reference recordings

`_assets/speaker_refs/vctk/wav48/` contains the selected original reference
recordings, without resampling or editing. Contains information from the CSTR
VCTK Corpus, which is made available under the ODC Attribution License 1.0:
https://opendatacommons.org/licenses/by/1-0/

Copyright (c) 2012, Centre for Speech Technology Research, University of Edinburgh.
Corpus constructed by Christophe Veaux, Junichi Yamagishi and Kirsten MacDonald.
Corpus record: https://doi.org/10.7488/ds/1994
The original corpus README and license notice are retained in `VCTK-README.txt`.

## DEMAND noise recordings

`_assets/noise/<environment>/ch01.wav` contains the original selected channel 1
recordings. Joachim Thiemann, Nobutaka Ito and Emmanuel Vincent (2013),
"The Diverse Environments Multi-channel Acoustic Noise Database (DEMAND): A
database of multichannel environmental noise recordings."
Source: https://zenodo.org/records/1227121

The dataset description licenses the work and audio under Creative Commons
Attribution-ShareAlike 3.0 Unported:
https://creativecommons.org/licenses/by-sa/3.0/
That license continues to apply to the selected noise recordings.

## SAASR reference recordings

`_assets/speaker_refs/saasr/ref001.mp3` and `ref002.wav` are the reference inputs
distributed with the local SAASR portable configuration. They are retained
unchanged to preserve the original selected voices; their source hashes are in
`manifest.json`. They are not VCTK recordings.

## Model

Qwen3-TTS-12Hz-1.7B-Base, Qwen team, Apache License 2.0:
https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base
Model files must be obtained separately.
