"""평가 집계와 CLI의 조건 전달·결과 보존을 검증한다."""

import csv
import json
from unittest.mock import Mock

import pytest

from drone_rl import evaluate


@pytest.fixture(autouse=True)
def deciders(monkeypatch):
    choices = {name: (lambda obs, last: ("hold_course", {})) for name in evaluate.DECIDERS}
    load = Mock(side_effect=choices.__getitem__)
    monkeypatch.setattr(evaluate, "load_decider", load)
    return load, choices


def result(success=True, collisions=0, time_s=20.0):
    return {"success": success, "finished": True, "collisions": collisions, "on_road": success,
            "off_road_m": 0.5 if success else 5.0, "time_s": time_s, "max_x_m": 25.0, "clean_x_m": 10.0}


def invoke(monkeypatch, output, *options):
    monkeypatch.setattr("sys.argv", ["evaluate", *options, "--output", str(output)])
    evaluate.main()


def test_counts_collision_flights_and_success_only_time():
    rows = [{"decide": "rule", "result": item} for item in
            [result(time_s=10), result(time_s=30), result(False, 8, 60), result(False, 0, 60)]]
    assert evaluate.summarize(rows) == [{
        "decide": "rule", "episodes": 4, "successes": 2, "success_rate": 0.5,
        "collision_flights": 1, "collision_rate": 0.25, "mean_success_time_s": 20.0,
    }]


def test_no_success_has_no_time_average():
    summary = evaluate.summarize([{"decide": "rule", "result": result(False, 0, 60)}])
    assert summary[0]["successes"] == 0  # finished=True여도 success=False면 실패다.
    assert summary[0]["mean_success_time_s"] is None
    assert "—" in evaluate._table(summary)
    assert evaluate.summarize([]) == []


def test_cli_saves_matching_seed_runs_and_all_raw_fields(monkeypatch, tmp_path, capsys, deciders):
    load, choices = deciders
    calls = []

    def fly(**kwargs):
        calls.append(kwargs)
        return result(kwargs["decide"] is choices["rule"])

    monkeypatch.setattr(evaluate, "run_episode", fly)
    output = tmp_path / "run"
    invoke(monkeypatch, output, "rule", "none", "--episodes", "2", "--seed-start", "1000", "--seconds", "0.5")
    assert [call.args[0] for call in load.call_args_list] == ["rule", "none"]
    assert calls == [{"seed": seed, "decide": choices[decide], "seconds": 0.5}
                     for decide in ("rule", "none") for seed in (1000, 1001)]
    rows = [json.loads(line) for line in (output / "episodes.jsonl").read_text().splitlines()]
    assert rows == [{"decide": decide, "seed": seed, "result": result(decide == "rule")}
                    for decide in ("rule", "none") for seed in (1000, 1001)]
    metadata = json.loads((output / "metadata.json").read_text())
    assert (metadata["decisions"], metadata["episodes"], metadata["seed_start"], metadata["seconds"]) == (
        ["rule", "none"], 2, 1000, 0.5)
    assert len(metadata["source_sha256"]["run.py"]) == 64
    with (output / "summary.csv").open(newline="") as file:
        summary = list(csv.DictReader(file))
    assert [(row["decide"], row["successes"], row["mean_success_time_s"]) for row in summary] == [
        ("rule", "2", "20.0"), ("none", "0", "")]
    assert capsys.readouterr().out == (output / "summary.md").read_text()


@pytest.mark.parametrize("name", evaluate.DECIDERS)
def test_each_decider_loads_once_for_fifty_seeds(monkeypatch, tmp_path, deciders, name):
    load, choices = deciders
    calls = []
    monkeypatch.setattr(evaluate, "run_episode", lambda **kw: calls.append(kw) or result())
    invoke(monkeypatch, tmp_path / "run", name)
    load.assert_called_once_with(name)
    assert calls == [{"seed": seed, "decide": choices[name], "seconds": 60.0} for seed in range(50)]


@pytest.mark.parametrize("options", [
    ("--episodes", "0"), ("--episodes", "-1"), ("--seed-start", "-1"),
    ("--seconds", "0"), ("--seconds", "-1"), ("--seconds", "nan"), ("--seconds", "inf"),
    ("rule",), ("human",),
])
def test_invalid_options_do_not_start_flights(monkeypatch, tmp_path, options):
    monkeypatch.setattr(evaluate, "run_episode", lambda **kw: pytest.fail("must reject before flying"))
    output = tmp_path / "run"
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, output, "rule", *options)
    assert error.value.code == 2
    assert not output.exists()


@pytest.mark.parametrize("error", [ModuleNotFoundError("laya"), RuntimeError("simulation"), KeyboardInterrupt()])
def test_error_preserves_previous_results_without_a_success_table(monkeypatch, tmp_path, error):
    output = tmp_path / "run"

    def fly(**kwargs):
        if kwargs["seed"] == 1:
            saved = [json.loads(line) for line in (output / "episodes.jsonl").read_text().splitlines()]
            assert saved == [{"decide": "laya", "seed": 0, "result": result()}]
            raise error
        return result()

    monkeypatch.setattr(evaluate, "run_episode", fly)
    with pytest.raises(type(error)):
        invoke(monkeypatch, output, "laya", "--episodes", "2")
    rows = [json.loads(line) for line in (output / "episodes.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and rows[1]["seed"] == 1
    assert rows[1]["error"].startswith(type(error).__name__)
    assert "result" not in rows[1]
    assert not (output / "summary.csv").exists()
    assert not (output / "summary.md").exists()


def test_existing_results_are_not_overwritten(monkeypatch, tmp_path):
    saved = tmp_path / "episodes.jsonl"
    saved.write_text("existing results\n")
    monkeypatch.setattr(evaluate, "run_episode", lambda **kw: pytest.fail("must not fly"))
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, tmp_path, "rule")
    assert error.value.code == 2
    assert saved.read_text() == "existing results\n"


def test_default_output_uses_a_new_folder(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(evaluate, "run_episode", lambda **kw: result())
    monkeypatch.setattr("sys.argv", ["evaluate", "rule", "--episodes", "1"])
    evaluate.main()
    folders = list((tmp_path / "results").glob("evaluation-*"))
    assert len(folders) == 1 and (folders[0] / "summary.csv").is_file()


def test_loading_failure_preserves_previous_mode(monkeypatch, tmp_path, deciders):
    load, choices = deciders
    load.side_effect = [choices["none"], FileNotFoundError("missing model")]
    flights = Mock(return_value=result())
    monkeypatch.setattr(evaluate, "run_episode", flights)
    output = tmp_path / "run"
    with pytest.raises(FileNotFoundError, match="missing model"):
        invoke(monkeypatch, output, "none", "laya-rl", "--episodes", "1")
    assert flights.call_count == 1
    rows = [json.loads(line) for line in (output / "episodes.jsonl").read_text().splitlines()]
    assert rows == [{"decide": "none", "seed": 0, "result": result()},
                    {"decide": "laya-rl", "stage": "load", "error": "FileNotFoundError: missing model"}]
    assert not (output / "summary.csv").exists() and not (output / "summary.md").exists()


def test_reused_decider_starts_each_real_flight_with_hold_course(monkeypatch, tmp_path, deciders):
    lasts = []

    def choose(obs, last):
        lasts.append(last)
        return "brake", {}

    load, _ = deciders
    load.side_effect = None
    load.return_value = choose
    monkeypatch.setattr("drone_rl.run.load_decider", lambda name: pytest.fail("must reuse loaded function"))
    invoke(monkeypatch, tmp_path / "run", "laya-rl", "--episodes", "2", "--seed-start", "1000", "--seconds", "0.002")
    load.assert_called_once_with("laya-rl")
    assert lasts == ["hold_course", "hold_course"]
