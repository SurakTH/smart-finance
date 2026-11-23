"""Container-local worker liveness check."""
from pathlib import Path
import time

HEARTBEAT = Path('/tmp/smart-finance-worker-heartbeat')
MAX_HEARTBEAT_AGE_SECONDS = 30


if __name__ == '__main__':
    try:
        age = time.time() - HEARTBEAT.stat().st_mtime
    except OSError:
        raise SystemExit('Worker heartbeat missing') from None
    if age > MAX_HEARTBEAT_AGE_SECONDS:
        raise SystemExit('Worker heartbeat stale')
