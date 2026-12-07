"""RunPod Serverless entry point. The container starts this; RunPod calls handler() per job."""

import runpod

from worker.core import WorkerConfig, WorkerError, run_job

CONFIG = WorkerConfig.from_env()  # fail at boot, not on the first job, if misconfigured


def handler(job):
    try:
        return run_job(job["input"], CONFIG)
    except WorkerError as error:
        # Returning "error" marks the RunPod job FAILED. The backend logs it; users see a generic message.
        return {"error": str(error)}


if __name__ == "__main__":
    runpod.serverless.start({"handler": handler})
