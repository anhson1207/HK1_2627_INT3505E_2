"""Tạo HTTP traffic thật vào API local, không ghi trực tiếp metrics."""
import argparse
import concurrent.futures
import collections
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def worker(base_url, deadline, mode, worker_id):
    counts = collections.Counter()
    n = worker_id
    while time.monotonic() < deadline:
        n += 1
        if mode == "slow":
            req = Request(base_url + "/demo/slow")
        elif n % 10 == 0:
            req = Request(base_url + "/demo/error")
        else:
            req = Request(base_url + "/orders", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(req, timeout=8) as resp:
                counts[resp.status] += 1
        except HTTPError as exc:
            counts[exc.code] += 1
            exc.close()
        except (URLError, TimeoutError):
            counts["connection_error"] += 1
        time.sleep(0.2)
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--mode", choices=["normal", "slow"], default="normal")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.seconds < 1 or not 1 <= args.workers <= 8:
        parser.error("seconds must be positive; workers must be 1..8")
    base = args.base_url.rstrip("/")
    with urlopen(base + "/health", timeout=5) as resp:
        assert resp.status == 200
    deadline = time.monotonic() + args.seconds
    print(f"Generating {args.mode} traffic for {args.seconds}s ...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(worker, base, deadline, args.mode, i) for i in range(args.workers)]
        counts = collections.Counter()
        for job in jobs:
            counts.update(job.result())
    print("HTTP status counts:", dict(counts))
    if counts["connection_error"]:
        raise SystemExit("Connection errors occurred; check docker compose logs app")
    if args.mode == "normal" and not counts[201]:
        raise SystemExit("No successful order requests")
    if args.mode == "slow" and not counts[200]:
        raise SystemExit("No successful slow requests")


if __name__ == "__main__":
    main()
