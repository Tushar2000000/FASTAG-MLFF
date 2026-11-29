"""
OCR accuracy benchmark: legacy pipeline vs new pipeline, same labelled images.

    python tests/benchmarks/ocr_benchmark.py --pipeline new \
        --labels tests/benchmarks/ocr_labels.csv --images-root /bench/images --out /bench/new.jsonl
    python tests/benchmarks/ocr_benchmark.py --pipeline legacy --legacy-module /bench/legacy_anpr_service.py ...
    python tests/benchmarks/ocr_benchmark.py --summarize /bench/legacy.jsonl /bench/new.jsonl

Outcomes per image:
  exact       predicted plate == label
  incorrect   a plate was returned but it is wrong
  unreadable  no plate returned (no detection, unreadable, or rejected)
  crashed     the process died on this image (e.g. out of memory)

For the new pipeline it also records whether the read was HIGH confidence
(eligible for automatic toll/violation) - a wrong HIGH read is the costly case.

Results are appended per image (JSON lines) so a crash loses nothing; rerun
the same command to resume.
"""
import argparse
import csv
import importlib.util
import json
import os
import sys
import threading
import time


def rss_mb():
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


class PeakRSS:
    def __enter__(self):
        self.peak = rss_mb()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def _run(self):
        while not self._stop.is_set():
            self.peak = max(self.peak, rss_mb())
            time.sleep(0.02)

    def __exit__(self, *a):
        self._stop.set()
        self._t.join()


def load_labels(path):
    with open(path, newline="") as fh:
        lines = [l for l in fh if not l.startswith("#")]
    return [(r["image"], r["plate"].strip().upper()) for r in csv.DictReader(lines) if r.get("plate")]


def new_pipeline():
    from app.services import anpr_service as A
    from app.services.image_io import ImageValidationError, load_image_rgb
    from app.utils.memory import release_memory

    def run(path):
        try:
            img = load_image_rgb(path)
        except ImageValidationError as e:
            return {"pred": None, "note": e.code}
        try:
            a = A.analyze_image(img)
        finally:
            img.close()
            release_memory()  # same as scan_anpr does in production
        best = a["best"]
        if not a["boxes"]:
            return {"pred": None, "note": "NO_PLATE_DETECTED"}
        if best is None:
            return {"pred": None, "note": "PLATE_UNREADABLE"}
        return {"pred": best["text"], "high": a["high_confidence"], "ocr_conf": best["confidence"],
                "tier": best["tier"], "det_conf": round(a["det_conf"], 3), "support": best["support"],
                "rival": best["rival"], "plate_px": a.get("plate_px"), "candidates": best["candidates"]}
    return run


def legacy_pipeline(module_path):
    spec = importlib.util.spec_from_file_location("legacy_anpr_service", module_path)
    L = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)

    def run(path):
        det = L.detect_plate(path)
        if det is None:
            return {"pred": None, "note": "NO_PLATE_DETECTED"}
        ocr = L.read_plate(det["cropped_path"])
        if ocr is None:
            return {"pred": None, "note": "OCR_FAILED"}
        return {"pred": ocr["text"], "ocr_conf": ocr["confidence"]}
    return run


def outcome(pred, label):
    if pred is None:
        return "unreadable"
    return "exact" if pred == label else "incorrect"


def bench(args):
    labels = load_labels(args.labels)
    done, inflight = {}, None
    if os.path.exists(args.out):
        for line in open(args.out):
            rec = json.loads(line)
            if rec.get("inflight"):
                inflight = rec["image"]
            else:
                done[rec["image"]] = rec
    out = open(args.out, "a")
    if inflight and inflight not in done:
        # The previous run died while processing this image.
        label = dict(labels).get(inflight)
        rec = {"image": inflight, "label": label, "pred": None, "outcome": "crashed", "note": "process died"}
        out.write(json.dumps(rec) + "\n"); out.flush()
        done[inflight] = rec

    run = new_pipeline() if args.pipeline == "new" else legacy_pipeline(args.legacy_module)
    for image, label in labels:
        if image in done:
            continue
        out.write(json.dumps({"image": image, "inflight": True}) + "\n"); out.flush()
        path = os.path.join(args.images_root, image)
        t0 = time.time()
        with PeakRSS() as m:
            try:
                res = run(path)
            except Exception as e:
                res = {"pred": None, "note": f"exception: {type(e).__name__}: {e}"[:200]}
        rec = {"image": image, "label": label, **res, "outcome": outcome(res.get("pred"), label),
               "seconds": round(time.time() - t0, 2), "peak_rss_mb": round(m.peak)}
        out.write(json.dumps(rec) + "\n"); out.flush()
        print(f"{rec['outcome']:<10} {label:<12} {str(rec.get('pred')):<12} {rec['seconds']:>6}s "
              f"{rec['peak_rss_mb']:>5}MB {image}", flush=True)


def summarize(paths):
    for p in paths:
        recs = {}
        for line in open(p):
            r = json.loads(line)
            if not r.get("inflight"):
                recs[r["image"]] = r
        rs = list(recs.values())
        n = len(rs)
        by = {k: sum(1 for r in rs if r["outcome"] == k) for k in ("exact", "incorrect", "unreadable", "crashed")}
        times = sorted(r["seconds"] for r in rs if "seconds" in r)
        peaks = [r["peak_rss_mb"] for r in rs if "peak_rss_mb" in r]
        s = {"file": os.path.basename(p), "images": n, **by,
             "exact_pct": round(100 * by["exact"] / n, 1) if n else 0,
             "median_s": times[len(times) // 2] if times else None,
             "p90_s": times[int(len(times) * 0.9)] if times else None,
             "max_peak_rss_mb": max(peaks) if peaks else None}
        if any("high" in r for r in rs):
            hi = [r for r in rs if r.get("high")]
            s["high_conf_reads"] = len(hi)
            s["high_conf_correct"] = sum(1 for r in hi if r["outcome"] == "exact")
            s["high_conf_wrong"] = sum(1 for r in hi if r["outcome"] == "incorrect")
            s["low_conf_reads_to_manual_review"] = sum(1 for r in rs if r.get("pred") and not r.get("high"))
        print(json.dumps(s))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pipeline", choices=["new", "legacy"])
    ap.add_argument("--legacy-module")
    ap.add_argument("--labels")
    ap.add_argument("--images-root", default=".")
    ap.add_argument("--out")
    ap.add_argument("--summarize", nargs="+")
    a = ap.parse_args()
    if a.summarize:
        summarize(a.summarize)
    else:
        sys.path.insert(0, os.getcwd())
        bench(a)
