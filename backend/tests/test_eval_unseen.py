import json

from fakes import FakeScreener, FakeSegmenter, detected_fish
from scripts import eval_unseen


def test_labeled_screener_report_counts_correct_and_wrong_predictions(tmp_path, jpeg, monkeypatch, capsys):
    for label in ("Healthy", "skin_erosion"):
        directory = tmp_path / label
        directory.mkdir()
        (directory / "pond.jpg").write_bytes(jpeg)
    monkeypatch.setattr(eval_unseen, "Screener", lambda _weights: FakeScreener("Skin erosion"))
    output = tmp_path / "report.json"
    assert eval_unseen.main(["--screener", str(tmp_path), "--out", str(output)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert json.loads(output.read_text(encoding="utf-8")) == report
    result = report["screener"]
    assert (result["n"], result["accuracy"]) == (2, 0.5)
    assert result["confusion_matrix"]["Healthy"]["Skin erosion"] == 1
    assert result["confusion_matrix"]["Skin erosion"]["Skin erosion"] == 1
    assert result["per_class"]["Skin erosion"] == {
        "tp": 1, "fp": 1, "fn": 0, "precision": 0.5, "recall": 1.0, "f1": 0.6667,
    }


def test_unlabeled_screener_reports_predictions_without_metrics(tmp_path, jpeg):
    (tmp_path / "pond.jpg").write_bytes(jpeg)
    result = eval_unseen.evaluate_screener(tmp_path, FakeScreener("Healthy"), 0.25)
    assert result["note"] == "no ground truth: metrics not computed"
    assert result["n"] == 1
    assert result["predictions"] == [{"file": "pond.jpg", "truth": None, "pred": "Healthy", "conf": 0.9}]
    assert "accuracy" not in result and "per_class" not in result


def test_segmenter_cli_compares_only_images_labeled_in_counts_csv(tmp_path, jpeg, monkeypatch, capsys):
    for name in ("exact.jpg", "miss.jpg", "unlabeled.jpg"):
        (tmp_path / name).write_bytes(jpeg)
    counts = tmp_path / "counts.csv"
    counts.write_text("filename,count\nexact.jpg,2\nmiss.jpg,3\n", encoding="utf-8")
    monkeypatch.setattr(eval_unseen, "Screener", lambda _weights: FakeScreener(conf=0))
    monkeypatch.setattr(eval_unseen, "Segmenter", lambda _weights: FakeSegmenter([
        detected_fish(30, 30, 60, 50), detected_fish(180, 100, 70, 50),
    ]))
    assert eval_unseen.main(["--segmenter", str(tmp_path), "--counts", str(counts)]) == 0
    result = json.loads(capsys.readouterr().out)["segmenter"]
    assert (result["n"], result["mae"], result["rmse"], result["exact_match_rate"], result["mean_bias"]) == (
        2, 0.5, 0.707, 0.5, -0.5,
    )
    assert [(p["file"], p["system_count"], p["hand_count"], p["diff"]) for p in result["predictions"]] == [
        ("exact.jpg", 2, 2, 0), ("miss.jpg", 2, 3, -1), ("unlabeled.jpg", 2, None, None),
    ]
