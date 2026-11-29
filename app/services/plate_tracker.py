"""Low-frame-rate plate tracker for the video pipeline (no model dependencies)."""
import numpy as np


class PlateTracker:
    """
    Centre-distance tracker with a constant-velocity prediction.

    ByteTrack associates by box overlap (IoU). At ~5 analysed frames per
    second a plate moves a large fraction of its own height between frames,
    the overlap falls below ByteTrack's threshold and tracks are never
    confirmed. Matching on distance measured in plate heights, from a
    velocity-predicted position, keeps tracks stable at low frame rates.
    One instance per video: no state can leak between videos.
    """
    MAX_COST = 3.0          # max distance from prediction, in plate heights
    SIZE_RATIO = (0.5, 2.0) # allowed height change between matches

    def __init__(self, start_conf, max_misses=10):
        self.start_conf = start_conf
        self.max_misses = max_misses
        self.tracks = {}    # id -> dict(cx, cy, h, vx, vy, misses)
        self.next_id = 1

    def update(self, dets):
        """dets: [(x1, y1, x2, y2, conf)]. Returns [(track_id, det)]."""
        for t in self.tracks.values():
            t["misses"] += 1
        pairs = []
        for i, (x1, y1, x2, y2, conf) in enumerate(dets):
            cx, cy, h = (x1 + x2) / 2, (y1 + y2) / 2, max(1.0, y2 - y1)
            for tid, t in self.tracks.items():
                px, py = t["cx"] + t["vx"] * t["misses"], t["cy"] + t["vy"] * t["misses"]
                ratio = h / t["h"]
                if not (self.SIZE_RATIO[0] <= ratio <= self.SIZE_RATIO[1]):
                    continue
                cost = np.hypot(cx - px, cy - py) / max(h, t["h"])
                if cost <= self.MAX_COST:
                    pairs.append((cost, i, tid))
        pairs.sort()
        used_d, used_t, out = set(), set(), []
        for cost, i, tid in pairs:
            if i in used_d or tid in used_t:
                continue
            used_d.add(i); used_t.add(tid)
            out.append((tid, dets[i]))
        for i, d in enumerate(dets):
            if i not in used_d and d[4] >= self.start_conf:
                tid = self.next_id
                self.next_id += 1
                self.tracks[tid] = {"cx": (d[0] + d[2]) / 2, "cy": (d[1] + d[3]) / 2,
                                    "h": max(1.0, d[3] - d[1]), "vx": 0.0, "vy": 0.0, "misses": 1}
                used_t.add(tid)
                out.append((tid, d))
        for tid, d in out:
            t = self.tracks[tid]
            cx, cy = (d[0] + d[2]) / 2, (d[1] + d[3]) / 2
            step = max(1, t["misses"])           # frames since last match
            vx, vy = (cx - t["cx"]) / step, (cy - t["cy"]) / step   # 0 for a new track
            t["vx"], t["vy"] = 0.6 * vx + 0.4 * t["vx"], 0.6 * vy + 0.4 * t["vy"]
            t.update(cx=cx, cy=cy, h=max(1.0, d[3] - d[1]), misses=0)
        for tid in [k for k, t in self.tracks.items() if t["misses"] > self.max_misses]:
            del self.tracks[tid]
        return out

    def drop(self, tid):
        self.tracks.pop(tid, None)
