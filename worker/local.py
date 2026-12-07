"""Local entry point used by the backend's LocalDispatcher: job input JSON on stdin."""

import json
import sys

from worker.core import WorkerConfig, WorkerError, run_job


def main() -> int:
    try:
        result = run_job(json.load(sys.stdin), WorkerConfig.from_env())
    except (WorkerError, ValueError) as error:
        print(f"[worker] failed: {error}", flush=True)
        return 1
    print(f"[worker] {json.dumps(result)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
