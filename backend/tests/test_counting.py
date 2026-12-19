from itertools import combinations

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


@pytest.mark.parametrize("n_kept", [0, 1, 2])
def test_rescue_requires_an_existing_group_and_matching_disjoint_fragment(n_kept):
    kept = [fish((5, 10, 40, 55)), fish((50, 10, 85, 55))][:n_kept]
    fragment = fish((20, 70, 30, 90), 0.70, suppress_reason="fragment")
    speck = fish((65, 75, 69, 78), suppress_reason="speck")
    box = [15, 65, 34, 94]
    dets = [{"box": box, "conf": 0.95}, {"box": [61, 70, 76, 93], "conf": 0.94}]
    result, rescued = counting.rescue_from_screener(kept, [fragment, speck], dets, 100, 100)
    expected = [f["box"] for f in kept] + ([box] if n_kept == 2 else [])
    assert [f["box"] for f in result] == expected
    if n_kept == 2:
        [item] = rescued
        assert item["rescued"] and item["seg_conf"] == 0.70
        assert np.count_nonzero(item["mask"]) == 19 * 29
    else:
        assert rescued == []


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


def test_crowded_tags_are_on_canvas_and_disjoint():
    boxes = [(1 + i, 1 + i, 50 + i, 40 + i) for i in range(6)]
    sizes = [(30 + i, 18) for i in range(6)]
    tags = counting.place_tags(boxes, sizes, 160, 180)
    assert len(tags) == len(boxes)
    rects = [(x, y, x + w, y + h) for (x, y), (w, h) in zip(tags, sizes)]
    assert all(0 <= x < right <= 160 and 0 <= y < bottom <= 180 for x, y, right, bottom in rects)
    for (x, y, right, bottom), (xx, yy, rr, bb) in combinations(rects, 2):
        assert right <= xx or rr <= x or bottom <= yy or bb <= y
