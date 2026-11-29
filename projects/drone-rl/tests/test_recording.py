from unittest.mock import Mock

import mujoco
import numpy as np
import pytest

from drone_rl.recording import FPS, record, save_mp4


def test_record_samples_simulation_time_without_advancing_it(monkeypatch):
    class Sim:
        model = mujoco.MjModel.from_xml_string(
            '<mujoco><worldbody><geom type="plane" size="0 0 1"/>'
            '<body name="x2" pos="1 2 3" quat="1 0 0 1"/></worldbody></mujoco>'
        )
        data = mujoco.MjData(model)
        t = 0.0

    sim = Sim()
    mujoco.mj_forward(sim.model, sim.data)
    visual = sim.model.vis.global_
    original_visual = visual.offwidth, visual.offheight, visual.fovy
    renderer = Mock()
    renderer.render.return_value = np.zeros((880, 1180, 3), dtype=np.uint8)
    monkeypatch.setattr(mujoco, "Renderer", Mock(return_value=renderer))
    frames = record(sim)
    frame_count = 0
    try:
        for step in range(60 * 500):
            sim.t = step * 0.002
            if frames.capture() is not None:
                frame_count += 1
            assert sim.t == step * 0.002
            assert frames.capture() is None
    finally:
        frames.close()

    assert frame_count == 60 * FPS
    renderer.close.assert_called_once()
    data = renderer.update_scene.call_args.args[0]
    camera = renderer.update_scene.call_args.kwargs["camera"]
    assert data is sim.data
    assert camera.type == mujoco.mjtCamera.mjCAMERA_FREE
    np.testing.assert_array_equal(camera.lookat, [1, 2, 3])
    assert camera.azimuth == pytest.approx(90)
    assert (visual.offwidth, visual.offheight, visual.fovy) == original_visual

    pytest.importorskip("PIL")
    sim.drone_state = {"vel": [1, 0, 0]}
    sim.collisions = 0
    with record(sim, hud=True) as capture:
        frame = capture(
            decision={"maneuver": "climb", "probabilities": {"climb": 0.9, "brake": 0.1}, "risk": 0.8},
            applied="brake",
            observation={"sector_range_m": {"center": 0.8}, "target": {"visible": False}},
            source="Laya",
        )
        sim.t += 1 / FPS
        without_decision = capture(applied="hold_course", source="Fixed test action")
    assert frame.shape == (880, 1620, 3)
    np.testing.assert_array_equal(frame[:832, :1180], renderer.render.return_value[:832])
    np.testing.assert_array_equal(frame[675, 1450], [255, 181, 74])  # Selected climb bar.
    np.testing.assert_array_equal(frame[99, 1350], [34, 50, 140])  # Sky is beyond sensor range.
    assert frame[316, 1350, 0] > 200  # The visible floor is close.

    # Missing probabilities get a status line instead of a colored bar.
    np.testing.assert_array_equal(without_decision[675, 1450], [17, 24, 32])
    assert np.any(without_decision[666:690, 1202:1365] != [17, 24, 32])


def test_save_mp4_writes_playable_files_and_preserves_them_on_failure(tmp_path):
    imageio = pytest.importorskip("imageio.v2")
    pytest.importorskip("imageio_ffmpeg")
    for seed, value in enumerate((30, 200)):
        path = tmp_path / "videos" / f"seed-{seed}.mp4"
        with save_mp4(path) as writer:
            for _ in range(FPS):
                writer.append_data(np.full((16, 16, 3), value, dtype=np.uint8))
        with imageio.get_reader(path) as reader:
            assert reader.count_frames() == FPS
            assert reader.get_meta_data()["fps"] == FPS
            assert reader.get_data(0).mean() == pytest.approx(value, abs=3)
    previous_video = path.read_bytes()
    with pytest.raises(RuntimeError, match="flight failed"):
        with save_mp4(path) as writer:
            writer.append_data(np.zeros((16, 16, 3), dtype=np.uint8))
            raise RuntimeError("flight failed")
    assert path.read_bytes() == previous_video
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["seed-0.mp4", "seed-1.mp4"]
