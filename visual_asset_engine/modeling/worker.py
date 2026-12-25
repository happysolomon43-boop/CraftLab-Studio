"""Process boundary for native geometry workloads."""
import json
import sys
from .backend import evaluate

def main():
    try:
        if sys.platform != 'win32':
            import resource
            # Native allocations are bounded before loading the library. Parent also enforces wall time.
            for resource_id,limit in ((resource.RLIMIT_AS,2*1024**3),(resource.RLIMIT_CPU,300)):
                if resource_id==resource.RLIMIT_AS and sys.platform=='darwin':continue
                soft, hard = resource.getrlimit(resource_id)
                ceiling = min(limit, soft) if soft >= 0 else limit
                resource.setrlimit(resource_id, (ceiling, hard))
        print(json.dumps(evaluate(json.load(sys.stdin)), allow_nan=False))
    except (ValueError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
