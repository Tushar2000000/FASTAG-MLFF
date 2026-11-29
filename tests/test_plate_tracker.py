"""PlateTracker: stable IDs at low frame rates where IoU tracking fails."""
from app.services.plate_tracker import PlateTracker


def box(cx, cy, w=104, h=26, conf=0.6):
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, conf)


def test_fast_moving_plate_keeps_one_id():
    # 17 px per analysed frame on a 26 px plate: IoU ~0.2 (ByteTrack failed here).
    t = PlateTracker(start_conf=0.25)
    ids = {tid for i in range(30) for tid, _ in t.update([box(640, 100 + 17 * i)])}
    assert ids == {1}


def test_weak_detections_keep_track_but_cannot_start_one():
    t = PlateTracker(start_conf=0.25)
    assert t.update([box(640, 100, conf=0.12)]) == []          # too weak to start
    (tid, _), = t.update([box(640, 120, conf=0.6)])
    (tid2, _), = t.update([box(640, 140, conf=0.12)])         # weak but continues
    assert tid == tid2


def test_survives_missed_frames_with_velocity_prediction():
    t = PlateTracker(start_conf=0.25)
    for i in range(5):
        t.update([box(640, 100 + 20 * i)])
    t.update([]); t.update([])                                  # two missed frames
    (tid, _), = t.update([box(640, 100 + 20 * 7)])              # where velocity predicts
    assert tid == 1


def test_two_vehicles_side_by_side_get_separate_ids():
    t = PlateTracker(start_conf=0.25)
    seen = set()
    for i in range(10):
        for tid, d in t.update([box(300, 100 + 15 * i), box(900, 120 + 15 * i)]):
            seen.add((tid, d[0] < 600))
    assert seen == {(1, True), (2, False)}


def test_size_jump_starts_new_track():
    t = PlateTracker(start_conf=0.25)
    t.update([box(640, 300, w=104, h=26)])
    (tid, _), = t.update([box(640, 310, w=320, h=80)])          # 3x taller: different object
    assert tid == 2


def test_stale_tracks_are_pruned():
    t = PlateTracker(start_conf=0.25, max_misses=3)
    t.update([box(640, 100)])
    for _ in range(5):
        t.update([])
    assert t.tracks == {}
