# Building and publishing the Qwen Audio Agent image

The [Qwen integration](../integrations/qwen_audio_agent/README.md) contains the
bridge source, dependency locks, Dockerfiles, and contract tests. The repository
build entry point delegates to that directory.

~~~bash
python3 requirements/build_image.py /path/to/qwen-audio-agent \
  --tag ghcr.io/YOUR_GITHUB_OWNER/qwen-audio-agent:0.5.4-scenario-clock
~~~

To distribute the build materials separately, export the integration directory
from the release commit.

~~~bash
git archive --format=tar.gz --output=qwen-bridge.tar.gz HEAD:integrations/qwen_audio_agent
~~~

Extract the archive and run its build script with a clean Qwen source checkout.
The source revision and archive hash used for the scenario-clock image are
recorded in [qwen-source-revision.txt](../integrations/qwen_audio_agent/qwen-source-revision.txt).
The [public config example](../integrations/qwen_audio_agent/config.gaia2.unified.public.example.json)
uses a placeholder GHCR owner. Set it to the owner publishing the built image.
