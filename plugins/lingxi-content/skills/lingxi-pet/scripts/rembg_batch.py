#!/usr/bin/env python3
"""Multi-video rembg scheduler: run rembg_cutout.py for several jobs in
parallel processes, sized to the machine.

Each job is one independent video (idle / working / ...). Every process loads
its own model copy (model + runtime; memory varies by model), so concurrency
is chosen from *available* memory, not core count alone:

  available > 6GB  -> up to 5 concurrent jobs
  3GB..6GB         -> 3
  1.5GB..3GB       -> 2
  otherwise        -> 1 (sequential, same as before)

Per-job results and the aggregated summary are JSON; a job failing frames
makes that job exit non-zero and the summary reports it, but sibling jobs are
not killed. Output of each job is identical to running rembg_cutout.py
directly (same parameters, per-frame independence).

jobs.json format (list; paths may be relative to --workspace):
  [
    {"name": "idle",      "frames_dir": "decimated/idle",
     "out_dir": "cutout/idle",  "json": "qa/cutout-idle.json"},
    ...
  ]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CUTOUT_SCRIPT = SCRIPT_DIR / "rembg_cutout.py"


def _available_memory_gb() -> float | None:
    try:
        import psutil
        return psutil.virtual_memory().available / (1024 ** 3)
    except Exception:
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        return float(line.split()[1]) / (1024 ** 2)
        except Exception:
            return None
    return None


def decide_concurrency(max_parallel: int, job_count: int) -> tuple[int, str]:
    """Return (concurrency, reason). max_parallel<=0 means auto."""
    if max_parallel > 0:
        return min(max_parallel, job_count), f"--max-parallel {max_parallel}"
    avail = _available_memory_gb()
    if avail is None:
        return min(2, job_count), "内存不可探测，保守取 2"
    if avail > 6:
        return min(5, job_count), f"可用内存 {avail:.1f}GB，取最多 5 路"
    if avail > 3:
        return min(3, job_count), f"可用内存 {avail:.1f}GB，取 3 路"
    if avail > 1.5:
        return min(2, job_count), f"可用内存 {avail:.1f}GB，取 2 路"
    return 1, f"可用内存 {avail:.1f}GB，串行执行"


def run_job(job: dict, workspace: Path, extra_args: list[str]) -> dict:
    def resolve(key: str) -> str:
        value = job.get(key)
        if not value:
            return ""
        p = Path(value)
        return str(p if p.is_absolute() else workspace / p)

    cmd = [
        sys.executable, str(CUTOUT_SCRIPT),
        "--frames-dir", resolve("frames_dir"),
        "--out-dir", resolve("out_dir"),
    ]
    json_path = job.get("json")
    if json_path:
        p = Path(json_path)
        cmd += ["--json", str(p if p.is_absolute() else workspace / p)]
    cmd += extra_args
    if job.get("model"):
        cmd.extend(["--model", str(job["model"])])
    if job.get("no_alpha_matting"):
        cmd.append("--no-alpha-matting")
    if job.get("fg_threshold") is not None:
        cmd.extend(["--fg-threshold", str(job["fg_threshold"])])
    if job.get("bg_threshold") is not None:
        cmd.extend(["--bg-threshold", str(job["bg_threshold"])])
    if job.get("erode") is not None:
        cmd.extend(["--erode", str(job["erode"])])

    name = job.get("name") or Path(job["frames_dir"]).name
    t0 = time.time()
    result = subprocess.run(cmd, capture_output=True, text=True)
    return {
        "name": name,
        "exit_code": result.returncode,
        "seconds": round(time.time() - t0, 1),
        "cmd": cmd,
        "stdout_tail": (result.stdout or "").strip().splitlines()[-3:],
        "stderr_tail": (result.stderr or "").strip().splitlines()[-5:],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多视频 rembg 并行调度（按可用内存自动选并行度）")
    ap.add_argument("--jobs-file", required=True, help="jobs JSON 文件（列表）")
    ap.add_argument("--workspace", default=".", help="相对路径的基准目录")
    ap.add_argument("--max-parallel", type=int, default=0,
                    help="强制并行度；0=按可用内存自动（默认）")
    ap.add_argument("--workers", type=int, default=1,
                    help="传给 rembg_cutout 的帧级线程数（默认 1；低内存机器建议 1-2）")
    ap.add_argument("--model", default=None,
                    help="传给 rembg_cutout 的模型名称（如 isnet-anime）")
    ap.add_argument("--no-alpha-matting", dest="no_alpha_matting", action="store_true",
                    help="传给 rembg_cutout 关闭 alpha matting")
    ap.add_argument("--fg-threshold", type=int, default=None,
                    help="传给 rembg_cutout 的前景色阈值")
    ap.add_argument("--bg-threshold", type=int, default=None,
                    help="传给 rembg_cutout 的背景色阈值")
    ap.add_argument("--erode", type=int, default=None,
                    help="传给 rembg_cutout 的腐蚀尺寸")
    ap.add_argument("--json", dest="json_path", default="", help="汇总报告输出路径")
    args = ap.parse_args(argv)

    workspace = Path(args.workspace).resolve()
    jobs = json.loads(Path(args.jobs_file).read_text(encoding="utf-8"))
    if not isinstance(jobs, list) or not jobs:
        print(json.dumps({"status": "fail", "error": "jobs 文件须为非空数组"}, ensure_ascii=False))
        return 2
    for job in jobs:
        if not job.get("frames_dir") or not job.get("out_dir"):
            print(json.dumps({"status": "fail", "error": f"job 缺 frames_dir/out_dir: {job}"}, ensure_ascii=False))
            return 2

    concurrency, reason = decide_concurrency(args.max_parallel, len(jobs))
    print(f"[batch] {len(jobs)} jobs, concurrency={concurrency} ({reason})", flush=True)

    extra_args = ["--workers", str(args.workers)]
    if args.model:
        extra_args.extend(["--model", args.model])
    if args.no_alpha_matting:
        extra_args.append("--no-alpha-matting")
    if args.fg_threshold is not None:
        extra_args.extend(["--fg-threshold", str(args.fg_threshold)])
    if args.bg_threshold is not None:
        extra_args.extend(["--bg-threshold", str(args.bg_threshold)])
    if args.erode is not None:
        extra_args.extend(["--erode", str(args.erode)])
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda j: run_job(j, workspace, extra_args), jobs))

    summary = {
        "status": "ok" if all(r["exit_code"] == 0 for r in results) else "partial_fail",
        "job_count": len(results),
        "concurrency": concurrency,
        "concurrency_reason": reason,
        "total_seconds": round(time.time() - t0, 1),
        "jobs": results,
    }
    if args.json_path:
        Path(args.json_path).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_path).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in
                      ("status", "job_count", "concurrency", "total_seconds")},
                     ensure_ascii=False))
    for r in results:
        print(f"[job] {r['name']}: exit={r['exit_code']} {r['seconds']}s", flush=True)
    return 0 if summary["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
