"""MuJoCo flight recording with the chase-camera layout from jev-drone."""

import math
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import mujoco
import numpy as np

from .sensors import BLOCKED_RANGE_M, MAX_RANGE_M

FPS = 30
_WIDTH, _HEIGHT = 1180, 880
_DEPTH_WIDTH, _DEPTH_HEIGHT = 64, 48


def record(sim, *, hud=False):
    """Open a frame recorder. Call capture before each physics step, then close."""
    return _FlightFrames(sim, hud)


class _FlightFrames:
    """Sample at 30 fps without advancing the simulation or retaining frames."""

    def __init__(self, sim, hud):
        self._sim, self._hud = sim, hud
        self._camera = mujoco.MjvCamera()
        self._camera.type = mujoco.mjtCamera.mjCAMERA_FREE
        self._camera.distance = 2.9
        self._camera.elevation = -10.0
        self._drone = sim.data.body("x2")
        self._start_time, self._frame_index = sim.t, 0
        visual = sim.model.vis.global_
        original_size = visual.offwidth, visual.offheight
        try:
            visual.offwidth = max(visual.offwidth, _WIDTH)
            visual.offheight = max(visual.offheight, _HEIGHT)
            self._renderer = mujoco.Renderer(sim.model, width=_WIDTH, height=_HEIGHT)
        finally:
            visual.offwidth, visual.offheight = original_size

    def capture(self, *, decision=None, applied=None, observation=None, source=None):
        """Return a due RGB frame. Applied is the command sent to the pilot."""
        sim, camera, drone = self._sim, self._camera, self._drone
        if sim.t - self._start_time + 1e-9 < self._frame_index / FPS:
            return None
        w, x, y, z = drone.xquat
        yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
        camera.lookat[:] = drone.xpos
        camera.azimuth = math.degrees(yaw)
        visual = sim.model.vis.global_
        original_fovy = visual.fovy
        try:
            visual.fovy = 50
            self._renderer.update_scene(sim.data, camera=camera)
        finally:
            visual.fovy = original_fovy
        frame = self._renderer.render()
        self._frame_index += 1
        if self._hud:
            depth = _onboard_depth(sim, drone, yaw)
            return _draw_hud(frame, depth, sim, decision, applied, observation, source)
        return frame

    def close(self):
        self._renderer.close()

    def __enter__(self):
        return self.capture

    def __exit__(self, *_exc):
        self.close()


def _depth_rays():
    # Match the observation camera's 110-degree vertical field and -12-degree pitch.
    tan_vertical = math.tan(math.radians(55))
    horizontal = np.linspace(1, -1, _DEPTH_WIDTH) * tan_vertical * _DEPTH_WIDTH / _DEPTH_HEIGHT
    vertical = np.linspace(1, -1, _DEPTH_HEIGHT) * tan_vertical
    left, up = np.meshgrid(horizontal, vertical)
    pitch = math.radians(-12)
    rays = np.stack((math.cos(pitch) - up * math.sin(pitch), left,
                     math.sin(pitch) + up * math.cos(pitch)), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


_DEPTH_RAYS = _depth_rays()


def _onboard_depth(sim, drone, yaw):
    cosine, sine = math.cos(yaw), math.sin(yaw)
    rays = _DEPTH_RAYS @ np.array([[cosine, sine, 0], [-sine, cosine, 0], [0, 0, 1]])
    distances = np.empty((_DEPTH_HEIGHT, _DEPTH_WIDTH))
    geom_ids = np.empty(distances.size, dtype=np.int32)
    mujoco.mj_multiRay(
        sim.model, sim.data, drone.xpos, rays.ravel(), None, True, drone.id,
        geom_ids, distances.ravel(), None, distances.size, MAX_RANGE_M,
    )
    return np.where(distances < 0, MAX_RANGE_M, np.minimum(distances, MAX_RANGE_M))


def _draw_hud(frame, depth, sim, decision, applied, observation, source):
    from PIL import Image, ImageDraw, ImageFont

    view = Image.fromarray(frame)
    background, track = "#111820", "#232e3a"
    amber, cyan, text, muted = "#ffb54a", "#5dd0ef", "#edf5fc", "#a9bccb"
    image = Image.new("RGB", (view.width + 440, view.height), background)
    image.paste(view)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=15)
    title = ImageFont.load_default(size=25)
    left, right = view.width + 22, image.width - 22
    decision = decision or {}
    observation = observation or {}
    chosen = decision.get("maneuver")

    def label(y, value, color=text):
        draw.text((left, y), value, font=font, fill=color)

    def meter(y, name, value, fraction, color):
        label(y, name, color)
        start, end = left + 127, right - 62
        draw.rectangle((start, y + 5, end, y + 13), fill=track)
        if fraction > 0:
            draw.rectangle((start, y + 5, start + round(min(fraction, 1) * (end - start)), y + 13), fill=color)
        draw.text((right, y), value, anchor="ra", font=font, fill=text)

    def distance_meter(y, name, distance):
        color = amber if distance < BLOCKED_RANGE_M else cyan
        meter(y, name, f"{distance:.1f} m", distance / MAX_RANGE_M, color)

    draw.text((left, 19), "LAYA FLIGHT", font=title, fill=amber)
    draw.text((right, 29), source or "Unknown source", anchor="ra", font=font, fill=muted)
    draw.line((left, 59, right, 59), fill=track)
    label(71, "ONBOARD DEPTH   64 x 48", cyan)
    # Encode actual near-to-far distances with warm-to-cool colors.
    stops = [0, 3, 10, MAX_RANGE_M]
    colors = [(255, 101, 33), (255, 197, 62), (64, 186, 201), (34, 50, 140)]
    rgb = np.stack([np.interp(depth, stops, channel) for channel in zip(*colors)], axis=-1).astype(np.uint8)
    image.paste(Image.fromarray(rgb).resize((312, 234), Image.Resampling.NEAREST), (left, 94))
    target = observation.get("target")
    if target:
        status = f"{target['range_m']:.1f} m" if target["visible"] else f"out of sight  {target.get('unseen_for_s', 0):.1f} s"
        label(336, f"Target  {status}", muted)

    label(370, "FREE SPACE BY SECTOR", cyan)
    sectors = observation.get("sector_range_m", {})
    for row, sector in enumerate(("far_left", "left", "center", "right", "far_right")):
        if sector in sectors:
            distance_meter(393 + row * 21, sector.replace("_", " "), sectors[sector])
    label(513, "FREE SPACE AHEAD, STACKED", cyan)
    for row, (name, key) in enumerate((("if we climb", "free_ahead_above_m"),
                                       ("straight on", "free_ahead_level_m"),
                                       ("if we dive", "free_ahead_below_m"))):
        if key in observation:
            distance_meter(536 + row * 21, name, observation[key])

    draw.line((left, 604, right, 604), fill=track)
    label(615, "TACTICAL JUDGMENT", amber)
    if chosen and applied and chosen != applied:
        draw.text((right, 615), "COMMAND CHANGED", anchor="ra", font=font, fill=amber)
    label(639, f"Selected  {chosen or 'No decision'}")
    draw.text((right, 639), f"Commanded  {applied or 'None'}", anchor="ra", font=font, fill=text)
    probabilities = decision.get("probabilities") or {}
    if not probabilities:
        label(666, "No action probabilities", muted)
    for row, (action, probability) in enumerate(probabilities.items()):
        meter(666 + row * 21, action, f"{probability:.0%}", probability, amber if action == chosen else muted)
    if "risk" in decision:
        label(815, f"Risk  {decision['risk']:.2f}")
    if "target_truly_lost" in decision:
        lost = "yes" if decision["target_truly_lost"] else "no"
        label(838, f"Model reports target lost  {lost}")

    speed = np.linalg.norm(sim.drone_state["vel"])
    altitude = sim.data.body("x2").xpos[2]
    draw.rectangle((0, view.height - 48, view.width - 1, view.height - 1), fill=background)
    telemetry = f"{sim.t:6.1f} s      Speed {speed:.1f} m/s      Altitude {altitude:.2f} m      Contacts {sim.collisions}"
    draw.text((20, view.height - 34), telemetry, font=font, fill=text)
    return np.asarray(image)


@contextmanager
def save_mp4(path):
    """Yield an MP4 writer for streaming RGB frames at the recording rate.

    Publish the completed video only after the recording loop and encoder close.
    """
    import imageio.v2 as imageio

    destination = Path(path).expanduser()
    if destination.suffix.lower() != ".mp4":
        raise ValueError("The video path must end in .mp4")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        temporary = Path(directory) / "flight.mp4"
        with imageio.get_writer(
            temporary,
            fps=FPS,
            codec="libx264",
            quality=8,
            macro_block_size=1,
            pixelformat="yuv420p",
            output_params=["-movflags", "+faststart"],
        ) as writer:
            yield writer
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("No MP4 was written. Check that frames were captured and FFmpeg is available.")
        temporary.replace(destination)
