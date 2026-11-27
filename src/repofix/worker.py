"""Independent worker; expired leases are recovered from the last node checkpoint."""
import argparse
import time

from .config import Settings
from .services.tasks import TaskService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    service = TaskService(Settings.from_env())
    try:
        while True:
            run_id = service.broker.claim_task(2.0)
            completed = service.process_one(run_id)
            if args.once:
                return
            if not completed and not run_id:
                time.sleep(1)
    except KeyboardInterrupt:
        return
    finally:
        service.close()


if __name__ == "__main__":
    main()
