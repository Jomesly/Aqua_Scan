import numpy as np
import pytest

from tilapiers.vision import counting


def fish(box, score=0.95, **extra):
    return {"box": list(box), "seg_conf": score, **extra}


def test_dedupe_keeps_the_strongest_box_and_a_disjoint_fish():
    weaker = fish((11, 10, 51, 40), 0.72)
    stronger = fish((10, 10, 50, 40))
    disjoint = fish((60, 10, 90, 40), 0.85)
    kept, dropped = counting.dedupe([weaker, disjoint, stronger])
    assert kept == [stronger, disjoint]
    assert dropped == [{**weaker, "suppress_reason": "duplicate"}]


def test_fragment_filters_use_box_area_even_with_a_sparse_mask():
    large = fish((5, 5, 55, 65))
    speck = fish((70, 5, 75, 11))
    fragment = fish((70, 20, 90, 40), 0.89)
    confident_small = fish((70, 45, 90, 65), 0.90)
    sparse_mask = np.zeros((20, 35), dtype=np.uint8)
    sparse_mask[10, :] = 255
    sparse = fish((60, 75, 95, 95), 0.75, mask=sparse_mask, rect=(60, 75, 35, 20), mask_frac=0.0035)
    kept, dropped = counting.suppress_fragments([large, speck, fragment, confident_small, sparse], 100, 100)
    assert [f["box"] for f in kept] == [f["box"] for f in (large, confident_small, sparse)]
    assert [(f["box"], f["suppress_reason"]) for f in dropped] == [
        (speck["box"], "speck"), (fragment["box"], "fragment"),
    ]


def test_fish5_body_and_tail_share_one_whole_fish_box():
    body = fish((137, 196, 465, 599), 0.770)
    tail = fish((192, 89, 421, 223), 0.744)
    whole = {"box": [101, 54, 486, 612], "conf": 0.942}
    [merged] = counting.merge_into_whole_fish([body, tail], [whole], 640, 640)
    assert merged["box"] == [137, 89, 465, 599]
    assert merged["merged_count"] == 2
    assert merged["seg_conf"] == 0.770


# Rounded boxes and scores observed from the deployed models at the default cutoffs.
@pytest.mark.parametrize(("width", "height", "segments", "screener", "mode"), [
    pytest.param(452, 309, [((0, 255, 157, 309), .932), ((110, 186, 211, 275), .873),
                           ((45, 177, 104, 228), .786)], [((239, 90, 319, 173), .792)], "single", id="fish1-A"),
    pytest.param(512, 374, [((0, 26, 13, 52), .726), ((90, 107, 512, 297), .701),
                           ((171, 252, 273, 340), .686)], [((300, 153, 384, 238), .725)], "single", id="fish1-B"),
    pytest.param(529, 206, [], [((303, 79, 368, 118), .893)], "single", id="fish2-A"),
    pytest.param(162, 233, [], [((53, 93, 128, 144), .866)], "single", id="fish2-B"),
    pytest.param(248, 178, [], [((41, 74, 65, 95), .971)], "single", id="fish3-A"),
    pytest.param(136, 337, [((22, 7, 117, 297), .707)], [((51, 169, 90, 213), .823)], "single", id="fish3-B"),
    pytest.param(194, 260, [((0, 0, 94, 65), .904)], [((90, 130, 156, 173), .851)], "single", id="fish4-A"),
    pytest.param(260, 194, [((194, 0, 260, 91), .898)], [((85, 94, 131, 153), .837)], "single", id="fish4-B"),
    pytest.param(640, 640, [((137, 196, 465, 599), .770), ((192, 89, 421, 223), .744)],
                 [((101, 54, 486, 612), .942)], "single", id="fish5-A"),
    pytest.param(640, 640, [((188, 86, 419, 218), .828), ((127, 176, 463, 547), .719)],
                 [((104, 52, 489, 610), .942)], "single", id="fish5-B"),
    pytest.param(640, 640, [], [((72, 10, 514, 624), .959)], "single", id="fish6-A"),
    pytest.param(640, 640, [((215, 121, 472, 510), .750)], [((180, 33, 508, 527), .936)], "single", id="fish6-B"),
    pytest.param(2000, 1020, [((1447, 546, 1819, 970), .961), ((689, 42, 1319, 480), .961),
                              ((54, 62, 659, 383), .955), ((1422, 134, 1941, 406), .939),
                              ((19, 524, 659, 1002), .939)],
                 [((1404, 528, 1903, 984), .924), ((769, 568, 1205, 985), .909)], "batch", id="batch6"),
    pytest.param(640, 640, [], [], "none", id="blank"),
])
def test_demo_geometries_route_after_counting(width, height, segments, screener, mode):
    dets = [{"box": list(box), "conf": confidence} for box, confidence in screener]
    post = counting.postprocess([fish(box, score) for box, score in segments], dets, width, height)
    assert counting.route(post["fish"], dets, width, height) == mode


def test_fish1_corner_clutter_is_kept_but_does_not_vote_for_batch():
    corner = fish((0, 255, 157, 309), 0.932)
    body = fish((110, 186, 211, 275), 0.873)
    kept = counting.postprocess([corner, body], [], 452, 309)["fish"]
    assert len(kept) == 2
    assert counting.route(kept, [], 452, 309) == "single"


def test_rescue_and_duplicate_tag_placer_are_gone_from_counting():
    # Centroid pipeline.place_tags is the single tag placer; the screener never adds fish to a count.
    assert not hasattr(counting, "rescue_from_screener")
    assert not hasattr(counting, "place_tags")


def test_crowded_tray_keeps_every_real_fish_and_still_drops_specks():
    side = 1000
    real = [fish((10 + 40 * i, 10, 10 + 40 * i + 150, 160), 0.82) for i in range(22)]  # 2.25% of the frame each
    small_real = [fish((10 + 130 * i, 400, 10 + 130 * i + 122, 522), 0.80) for i in range(3)]  # 1.49% each
    specks = [fish((900, 600 + 80 * i, 960, 660 + 80 * i), 0.70) for i in range(2)]  # 0.36% each
    fragment = fish((700, 800, 777, 877), 0.70)  # 0.59%: under 35% of the median fish, under 0.9 confidence
    tray = real + small_real + specks + [fragment]
    assert len(tray) >= counting.CROWDED_MIN_COUNT
    kept, dropped = counting.suppress_fragments(tray, side, side)
    assert len(kept) == 25
    assert {tuple(f["box"]) for f in kept} == {tuple(f["box"]) for f in real + small_real}
    assert sorted(f["suppress_reason"] for f in dropped) == ["fragment", "speck", "speck"]


def test_small_group_still_uses_the_fixed_frame_floor():
    big = fish((0, 0, 300, 300))
    small = fish((400, 0, 520, 122), 0.80)  # 1.46% of a 1000 x 1000 frame
    kept, dropped = counting.suppress_fragments([big, small], 1000, 1000)
    assert [f["box"] for f in kept] == [big["box"]]
    assert [f["suppress_reason"] for f in dropped] == ["fragment"]


def test_declared_group_photo_keeps_two_to_five_small_fish():
    side = 1000
    distant = [fish((100 + 300 * i, 100, 100 + 300 * i + 141, 241), 0.80) for i in range(3)]  # ~2.0% each
    assert counting.suppress_fragments(distant, side, side)[0] == []  # Smart Capture routing: fixed floor
    kept, dropped = counting.suppress_fragments(distant, side, side, group_photo=True)
    assert len(kept) == 3 and dropped == []
    one_small = [fish((100, 100, 241, 241), 0.80)]
    assert len(counting.suppress_fragments(one_small, side, side, group_photo=True)[0]) == 1
    mixed = [fish((0, 0, 203, 203), 0.85), fish((300, 0, 430, 130), 0.80), fish((500, 0, 630, 130), 0.80)]
    assert len(counting.postprocess(mixed, [], side, side, group_photo=True)["fish"]) == 3


def test_declared_group_photo_still_drops_specks_and_fragments_beside_larger_fish():
    side = 1000
    real = [fish((0, 0, 280, 280), 0.90), fish((400, 0, 680, 280), 0.90)]  # ~7.8% each
    speck = fish((800, 800, 860, 860), 0.80)  # 0.36%
    fragment = fish((700, 500, 780, 580), 0.70)  # 0.64%: under 35% of the median fish
    kept, dropped = counting.suppress_fragments(real + [speck, fragment], side, side, group_photo=True)
    assert {tuple(f["box"]) for f in kept} == {tuple(f["box"]) for f in real}
    assert sorted(f["suppress_reason"] for f in dropped) == ["fragment", "speck"]


def test_dedupe_runs_inside_a_crowded_tray():
    tray = [fish((10 + 160 * (i % 6), 10 + 160 * (i // 6), 150 + 160 * (i % 6), 150 + 160 * (i // 6)), 0.9)
            for i in range(12)]
    duplicate = fish((12, 12, 148, 148), 0.60)
    kept = counting.postprocess(tray + [duplicate], [], 1000, 1000)
    assert len(kept["fish"]) == 12
    assert [d["suppress_reason"] for d in kept["dropped_dupes"]] == ["duplicate"]


LESION = {"cls": "Skin erosion", "conf": 0.80}


def test_uncovered_lesions_ignores_healthy_low_confidence_and_covered_hits():
    routing = [fish((0, 0, 100, 100)), fish((200, 0, 300, 100))]
    covered = {**LESION, "box": [10, 10, 60, 60]}
    outside = {**LESION, "box": [120, 150, 180, 210]}
    healthy = {"cls": "Healthy", "conf": 0.95, "box": [120, 150, 180, 210]}
    weak = {"cls": "Red sores", "conf": 0.20, "box": [120, 150, 180, 210]}
    unnamed = {"conf": 0.95, "box": [120, 150, 180, 210]}
    assert counting.uncovered_lesions(routing, [covered, healthy, weak, unnamed]) == []
    assert counting.uncovered_lesions(routing, [covered, outside, healthy]) == [outside]
    # Overlap below 20% of the smaller box counts as uncovered, at or above it as covered.
    edge = {**LESION, "box": [90, 0, 140, 50]}  # 10 x 50 overlap = 20% of the smaller box
    sliver = {**LESION, "box": [95, 0, 145, 50]}  # 5 x 50 overlap = 10%
    assert counting.uncovered_lesions(routing, [edge]) == []
    assert counting.uncovered_lesions(routing, [sliver]) == [sliver]


def test_uncovered_lesion_vetoes_batch_with_the_reason():
    two = [fish((50, 50, 150, 150)), fish((200, 50, 300, 150))]
    outside = {**LESION, "box": [120, 250, 180, 310]}
    assert counting.route_with_reason(two, [], 400, 400) == ("batch", None)
    assert counting.route_with_reason(two, [outside], 400, 400) == ("single", counting.LESION_VETO_REASON)
    assert counting.route_with_reason(two, [outside], 400, 400, screener_available=False) == ("batch", None)
    assert counting.route(two, [outside], 400, 400) == "single"


def segment_boxes(segments):
    return [fish(box, score) for box, score in segments]


def test_fish1_side_a_routes_single_and_its_lesion_is_uncovered_by_the_counted_body_fish():
    segments = [((0, 255, 157, 309), .932), ((110, 186, 211, 275), .873), ((45, 177, 104, 228), .786)]
    dets = [{"cls": "Skin erosion", "box": [239, 90, 319, 173], "conf": .792}]
    post = counting.postprocess(segment_boxes(segments), dets, 452, 309)
    # The small fragment is suppressed and the corner box does not vote, so one fish routes: single without a veto.
    assert [f["box"] for f in post["fish"]] == [[0, 255, 157, 309], [110, 186, 211, 275]]
    assert counting.route_with_reason(post["fish"], dets, 452, 309) == ("single", None)
    assert counting.uncovered_lesions([post["fish"][1]], dets) == dets


def test_lesion_beside_two_clear_fish_vetoes_the_fish1_side_a_body_pair():
    body_pair = [fish((110, 186, 211, 275), .873), fish((250, 186, 350, 275), .86)]
    dets = [{"cls": "Skin erosion", "box": [239, 90, 319, 173], "conf": .792}]
    kept = counting.postprocess(body_pair, dets, 452, 309)["fish"]
    assert counting.route_with_reason(kept, [], 452, 309) == ("batch", None)
    assert counting.route_with_reason(kept, dets, 452, 309) == ("single", counting.LESION_VETO_REASON)


def test_fish1_side_b_stays_single_with_a_covered_lesion():
    segments = [((0, 26, 13, 52), .726), ((90, 107, 512, 297), .701), ((171, 252, 273, 340), .686)]
    dets = [{"cls": "Skin erosion", "box": [300, 153, 384, 238], "conf": .725}]
    post = counting.postprocess(segment_boxes(segments), dets, 512, 374)
    assert [f["box"] for f in post["fish"]] == [[90, 107, 512, 297]]
    assert sorted(f["suppress_reason"] for f in post["suppressed"]) == ["fragment", "speck"]
    assert counting.route_with_reason(post["fish"], dets, 512, 374) == ("single", None)


def test_batch6_stays_batch_with_healthy_screener_hits_but_not_with_an_uncovered_lesion():
    segments = [((1447, 546, 1819, 970), .961), ((689, 42, 1319, 480), .961), ((54, 62, 659, 383), .955),
                ((1422, 134, 1941, 406), .939), ((19, 524, 659, 1002), .939)]
    healthy = [{"cls": "Healthy", "box": [1404, 528, 1903, 984], "conf": .924},
               {"cls": "Healthy", "box": [769, 568, 1205, 985], "conf": .909}]
    kept = counting.postprocess(segment_boxes(segments), healthy, 2000, 1020)["fish"]
    assert len(kept) == 5
    assert counting.route_with_reason(kept, healthy, 2000, 1020) == ("batch", None)
    gap_lesion = [{"cls": "Skin erosion", "box": [769, 568, 1205, 985], "conf": .909}]
    assert counting.route_with_reason(kept, gap_lesion, 2000, 1020) == ("single", counting.LESION_VETO_REASON)
