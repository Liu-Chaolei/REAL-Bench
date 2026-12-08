"""Render the selected Gaia2 benchmark scenes ahead of voice evaluation."""

import argparse
import errno
import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from realbench.data_model.saasr import SaasrConfig
from realbench.domains.gaia2.manifest import load_manifest, preset_task_ids
from realbench.voice.saasr_prepared import prepared_scene_path, prepared_scene_seed
from realbench.voice.saasr_worker import get_pool


def render_scene(settings, identity, pool, domain, task_id):
    """Publish complete scene files together and skip previously finished tasks."""
    scene_dir = prepared_scene_path(
        settings.prepared_scene_dir, domain, task_id, identity, pool.identities[0]
    )
    if (scene_dir / "scene.json").is_file():
        return "ready"

    started = time.monotonic()
    scene_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scene_dir.parent) as staging:
        output = Path(staging)
        scene = pool.submit(
            {
                "op": "prepare",
                "scene_yaml": str(settings.scene_for(domain, task_id)),
                "model_dir": str(settings.model_dir),
                "main_speaker_only": settings.main_speaker_only,
                "scene_seed": prepared_scene_seed(domain, task_id),
                "output_dir": str(output),
            },
            prepare=True,
        ).result()
        scene.pop("directory", None)
        (output / "scene.json").write_text(json.dumps(scene, indent=2) + "\n")
        try:
            output.rename(scene_dir)
        except OSError as error:
            if (
                error.errno not in {errno.EEXIST, errno.ENOTEMPTY}
                or not (scene_dir / "scene.json").is_file()
            ):
                raise
    return f"rendered in {time.monotonic() - started:.1f}s"


def main():
    """Render only tasks selected by the benchmark manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saasr-config", type=Path, required=True)
    manifest = load_manifest()
    parser.add_argument(
        "--benchmark", choices=sorted(manifest.presets), default="compact"
    )
    parser.add_argument("--task-ids", nargs="+")
    args = parser.parse_args()
    settings = SaasrConfig.from_file(args.saasr_config)
    if settings.prepared_scene_dir is None:
        parser.error("Set prepared_scene_dir in the SAASR runtime configuration")
    domain = "gaia2"
    task_ids = preset_task_ids(manifest.presets[args.benchmark])
    if args.task_ids:
        if missing := set(args.task_ids) - set(task_ids):
            parser.error(f"Tasks outside the selected benchmark: {sorted(missing)}")
        task_ids = list(dict.fromkeys(args.task_ids))

    print(
        f"Preparing {len(task_ids)} {domain} scenes in {settings.prepared_scene_dir}",
        flush=True,
    )
    identity = settings.preflight(domain, task_ids)
    pool = get_pool(settings)
    failures = 0
    with ThreadPoolExecutor(max_workers=len(settings.worker_commands)) as executor:
        jobs = {
            executor.submit(render_scene, settings, identity, pool, domain, key): key
            for key in task_ids
        }
        for count, job in enumerate(as_completed(jobs), 1):
            try:
                result = job.result()
            except Exception as error:
                result = f"failed: {error}"
                failures += 1
            print(f"[{count}/{len(task_ids)}] {jobs[job]} {result}", flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
