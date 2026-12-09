"""X2 flight control and basic maneuver guidance."""

import mujoco
import numpy as np


class MotorMixer:
    """Allocate body +Z thrust (N) and body torque about the COM (N m).

    Outputs follow model actuator order. Total thrust is clipped to capacity;
    torque is uniformly reduced when necessary to preserve that total thrust.
    Supports four direct, unit-gain X2 motors with equal 0..max thrust limits.
    """

    def __init__(self, model):
        if model.nu != 4 or sorted(model.actuator(i).name for i in range(4)) != [
            "thrust1", "thrust2", "thrust3", "thrust4",
        ]:
            raise ValueError("Expected exactly four X2 motors")
        if not np.all(model.actuator_trntype == mujoco.mjtTrn.mjTRN_SITE):
            raise ValueError("Expected site-based motors")
        if (np.any(model.actuator_dyntype != mujoco.mjtDyn.mjDYN_NONE)
                or np.any(model.actuator_gaintype != mujoco.mjtGain.mjGAIN_FIXED)
                or np.any(model.actuator_biastype != mujoco.mjtBias.mjBIAS_NONE)
                or not np.allclose(model.actuator_gainprm[:, 0], 1)):
            raise ValueError("Expected direct unit-gain motors without bias")
        limits = model.actuator_ctrlrange
        self.max_thrust = float(limits[0, 1])
        if (not model.actuator_ctrllimited.all() or not np.isfinite(limits).all()
                or self.max_thrust <= 0
                or not np.allclose(limits, [0, self.max_thrust])):
            raise ValueError("Expected equal finite 0..max motor limits")

        body = model.body("x2").id
        columns = []
        for motor in range(4):
            site = model.actuator_trnid[motor, 0]
            if model.site_bodyid[site] != body:
                raise ValueError("Motor sites must belong directly to the X2")
            rotation = np.empty(9)
            mujoco.mju_quat2Mat(rotation, model.site_quat[site])
            rotation = rotation.reshape(3, 3)
            force = rotation @ model.actuator_gear[motor, :3]
            if not np.allclose(force, [0, 0, 1]):
                raise ValueError("Expected unit body +Z motor force")
            arm = model.site_pos[site] - model.body_ipos[body]
            torque = np.cross(arm, force) + rotation @ model.actuator_gear[motor, 3:]
            columns.append(np.r_[force[2], torque])
        allocation = np.column_stack(columns)
        if not np.allclose(allocation[1:].sum(axis=1), 0, atol=1e-10):
            raise ValueError("Equal X2 motor thrust must produce zero COM torque")
        if np.linalg.matrix_rank(allocation) != 4:
            raise ValueError("Motor layout cannot control all three torque axes")
        self._inverse = np.linalg.inv(allocation)

    def mix(self, thrust_n, torque_nm):
        """Return four bounded thrusts; reject malformed/non-finite requests."""
        torque = np.asarray(torque_nm, dtype=float)
        if np.ndim(thrust_n) != 0 or torque.shape != (3,):
            raise ValueError("Expected scalar thrust and three torque components")
        thrust = float(thrust_n)
        if not np.isfinite(thrust) or not np.isfinite(torque).all():
            raise ValueError("Thrust and torque must be finite")
        collective = np.clip(thrust, 0, 4 * self.max_thrust) / 4
        with np.errstate(over="ignore", invalid="ignore"):
            delta = self._inverse @ np.r_[0, torque]
        if not np.isfinite(delta).all():
            raise ValueError("Torque request is too large to represent")
        room = np.where(delta > 0, self.max_thrust - collective, collective)
        ratios = np.divide(room, np.abs(delta), out=np.ones(4), where=delta != 0)
        scale = min(1.0, float(ratios.min()))
        return np.clip(collective + scale * delta, 0, self.max_thrust)


class AttitudeController:
    """Track a fixed body->world wxyz attitude with zero target angular rate.

    State uses the team's quat/angvel keys; angvel is body-frame rad/s.
    Natural frequency is in rad/s. This controller does not regulate altitude.
    Call act once per physics step; the caller supplies total thrust in N.
    """

    def __init__(self, model, natural_frequency=6.0, damping_ratio=1.0):
        gains = np.asarray([natural_frequency, damping_ratio], dtype=float)
        if gains.shape != (2,) or not np.isfinite(gains).all() or np.any(gains <= 0):
            raise ValueError("Expected positive finite frequency and damping")
        self.mixer = MotorMixer(model)
        body = model.body("x2").id
        rotation = np.empty(9)
        mujoco.mju_quat2Mat(rotation, model.body_iquat[body])
        rotation = rotation.reshape(3, 3)
        # Principal inertia is expressed in the inertial frame, not body axes.
        self._inertia = rotation @ np.diag(model.body_inertia[body]) @ rotation.T
        self._kp = natural_frequency**2
        self._kd = 2 * damping_ratio * natural_frequency

    @staticmethod
    def _quaternion(value):
        quat = np.asarray(value, dtype=float)
        if quat.shape != (4,) or not np.isfinite(quat).all():
            raise ValueError("Expected a finite wxyz quaternion")
        norm = np.linalg.norm(quat)
        if not np.isclose(norm, 1.0, rtol=0, atol=1e-6):
            raise ValueError("Expected a unit quaternion")
        return quat / norm

    def act(self, thrust_n, target_quat, drone_state):
        """Return four motor thrusts using shortest-rotation PD feedback."""
        target = self._quaternion(target_quat)
        current = self._quaternion(drone_state["quat"])
        omega = np.asarray(drone_state["angvel"], dtype=float)
        if omega.shape != (3,) or not np.isfinite(omega).all():
            raise ValueError("Expected three finite body angular velocities")
        error = np.empty(3)
        mujoco.mju_subQuat(error, target, current)
        with np.errstate(over="ignore", invalid="ignore"):
            torque = self._inertia @ (self._kp * error - self._kd * omega)
            torque += np.cross(omega, self._inertia @ omega)
        return self.mixer.mix(thrust_n, torque)


class AltitudeController:
    """Hold a world-frame height using vertical PD feedback and gravity feedforward.

    Call once per physics step with pos/vel in world-frame m and m/s.
    Default attitude is level, yaw zero; target_quat uses body->world wxyz.
    Intended for near-level flight, not inverted recovery or horizontal hold.
    No integral state: a fresh episode needs no controller reset.
    """

    def __init__(self, model):
        self.attitude = AttitudeController(model)
        self._mass = float(model.body_subtreemass[model.body("x2").id])
        gravity = model.opt.gravity
        if (not np.isfinite(gravity).all() or not np.allclose(gravity[:2], 0)
                or gravity[2] >= 0):
            raise ValueError("Expected gravity along world -Z")
        self._gravity = float(-gravity[2])
        self._kp, self._kd = 9.0, 6.0  # 3 rad/s, critical damping.

    def act(self, target_height_m, drone_state, target_quat=(1, 0, 0, 0)):
        """Return four 0..13 N motor thrusts for a feasible target height."""
        pos = np.asarray(drone_state["pos"], dtype=float)
        vel = np.asarray(drone_state["vel"], dtype=float)
        if (np.ndim(target_height_m) != 0 or not np.isfinite(target_height_m)
                or pos.shape != (3,) or vel.shape != (3,)
                or not np.isfinite(pos).all() or not np.isfinite(vel).all()):
            raise ValueError("Expected finite scalar height and three-vector pos/vel")
        quat = self.attitude._quaternion(drone_state["quat"])
        with np.errstate(over="ignore", invalid="ignore"):
            accel = self._kp * (float(target_height_m) - pos[2]) - self._kd * vel[2]
        if not np.isfinite(accel):
            raise ValueError("Altitude request is too large to represent")
        # Bound ascent/descent acceleration while retaining positive lift.
        accel = np.clip(accel, -0.5 * self._gravity, 0.5 * self._gravity)
        vertical_axis = 1 - 2 * (quat[1]**2 + quat[2]**2)
        # Limit compensation beyond 60 degrees to avoid division by zero.
        thrust = self._mass * (self._gravity + accel) / max(vertical_axis, 0.5)
        return self.attitude.act(thrust, target_quat, drone_state)


class VelocityController:
    """Track world-frame XY velocity (m/s), height (m), and yaw (radians).

    Speed is capped at 3 m/s, desired tilt at 20 degrees and lateral acceleration
    at 3 m/s^2. Intended for near-level flight; no obstacle or position control.
    Call every physics step. No accumulated state needs resetting between runs.
    """

    def __init__(self, model):
        self.altitude = AltitudeController(model)
        self._gravity = float(-model.opt.gravity[2])
        self._max_accel = min(3.0, self._gravity * np.tan(np.deg2rad(20)))

    def act(self, target_velocity_xy, target_height_m, drone_state, target_yaw_rad=0.0):
        """Return four motor thrusts; yaw does not rotate the world-frame command."""
        target = np.asarray(target_velocity_xy, dtype=float)
        velocity = np.asarray(drone_state["vel"], dtype=float)
        if (target.shape != (2,) or velocity.shape != (3,)
                or not np.isfinite(target).all() or not np.isfinite(velocity).all()
                or np.ndim(target_yaw_rad) != 0 or not np.isfinite(target_yaw_rad)):
            raise ValueError("Expected finite XY target, XYZ velocity and scalar yaw")
        with np.errstate(over="ignore", invalid="ignore"):
            speed = np.linalg.norm(target)
        if not np.isfinite(speed):
            raise ValueError("Velocity request is too large to represent")
        target = target * (3.0 / speed) if speed > 3.0 else target
        with np.errstate(over="ignore", invalid="ignore"):
            accel = 1.5 * (target - velocity[:2])
            magnitude = np.linalg.norm(accel)
        if not np.isfinite(magnitude):
            raise ValueError("Velocity error is too large to represent")
        if magnitude > self._max_accel:
            accel = accel * (self._max_accel / magnitude)
        # Aim body +Z along the required acceleration including gravity.
        up = np.r_[accel, self._gravity]
        up /= np.linalg.norm(up)
        heading = np.array([np.cos(target_yaw_rad), np.sin(target_yaw_rad), 0])
        left = np.cross(up, heading)
        left /= np.linalg.norm(left)  # Positive up[2] prevents a parallel heading.
        forward = np.cross(left, up)
        target_quat = np.empty(4)
        mujoco.mju_mat2Quat(target_quat, np.column_stack((forward, left, up)).ravel())
        return self.altitude.act(target_height_m, drone_state, target_quat)


class PositionController:
    """Track world XYZ position or brake back to the brake-entry pose.

    Call each physics step. Braking is not instantaneous and can overshoot;
    this controller does not avoid obstacles or plan a stopping distance.
    Reset for a new episode or when leaving brake for an external controller.
    """

    def __init__(self, model):
        self.velocity = VelocityController(model)
        self.reset()

    def reset(self):
        """Forget the latched brake position and yaw."""
        self._brake_position = None
        self._brake_yaw = None

    @staticmethod
    def _position(value):
        pos = np.asarray(value, dtype=float)
        if pos.shape != (3,) or not np.isfinite(pos).all():
            raise ValueError("Expected a finite world XYZ position")
        return pos

    def _control(self, target, drone_state, yaw):
        pos = self._position(drone_state["pos"])
        with np.errstate(over="ignore", invalid="ignore"):
            speed = 0.6 * (target[:2] - pos[:2])
            magnitude = np.linalg.norm(speed)
        if not np.isfinite(magnitude):
            raise ValueError("Position error is too large to represent")
        if magnitude > 1.5:
            speed = speed * (1.5 / magnitude)
        return self.velocity.act(speed, target[2], drone_state, yaw)

    def act(self, target_position_m, drone_state, target_yaw_rad=0.0):
        """Track XYZ (m) and yaw (rad); a valid command exits latched braking."""
        ctrl = self._control(self._position(target_position_m), drone_state, target_yaw_rad)
        self.reset()
        return ctrl

    def brake(self, drone_state):
        """Latch current XYZ/yaw on the first valid call, then hold that pose."""
        target, yaw = self._brake_position, self._brake_yaw
        if target is None:
            target = self._position(drone_state["pos"]).copy()
            quat = AttitudeController._quaternion(drone_state["quat"])
            rotation = np.empty(9)
            mujoco.mju_quat2Mat(rotation, quat)
            yaw = float(np.arctan2(rotation[3], rotation[0]))
        ctrl = self._control(target, drone_state, yaw)
        # Invalid input must not latch or replace an episode's brake target.
        self._brake_position, self._brake_yaw = target, yaw
        return ctrl


class Pilot:
    """Execute the six maneuvers each physics step; reset between episodes.

    Latch initial height. Gap entry shifts the lateral path 1 m;
    repeating the same action keeps that path, rather than accumulating shifts.
    Climb targets cruise height +0.9 m for the team's low beams, then returns.
    Climb height and longitudinal retreat remain compatible with gap commands.
    Close obstacles trigger a latched 0.5 m retreat; lateral motion stays independent.
    Range bands do not certify vertical clearance; this is not a general planner.
    Course follows visible targets (2 m slant-range stand-off, forward speed <=1.5 m/s).
    Reacquire moves toward a predicted target while sweeping and returning to cruise.
    Gap, brake and active climb take priority over tracking/searching.
    Invisible hold_course keeps its heading at 1 m/s; the caller selects search.
    """

    def __init__(self, model):
        self.position = PositionController(model)
        self._dt = float(model.opt.timestep)
        self._yaw_step = np.deg2rad(30) * model.opt.timestep
        self._search_yaw_step = np.deg2rad(90) * model.opt.timestep
        self.reset()

    def reset(self):
        """Clear all maneuver/episode targets before starting a new episode."""
        self.position.reset()
        self._maneuver = self._lane = self._height = self._yaw = None
        self._climb = None  # Entry XYZ, forward clearance point, crossing flag.
        self._backoff = None
        self._search, self._time = None, 0.0
        self._history, self._target_velocity = [], np.zeros(2)
        self._observation, self._measurement = None, None

    @staticmethod
    def _target(obs):
        target = obs.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("visible"), bool):
            raise ValueError("Expected a target dict with boolean visible")
        unseen = target.get("unseen_for_s")
        if unseen is None or np.ndim(unseen) != 0 or not np.isfinite(unseen) or unseen < 0:
            raise ValueError("Expected finite nonnegative unseen_for_s")
        bearing, distance = target.get("bearing_deg"), target.get("range_m")
        if target["visible"]:
            values = np.asarray([bearing, distance], dtype=float)
            if (values.shape != (2,) or not np.isfinite(values).all()
                    or abs(values[0]) > 180 or not 0 < values[1] <= 25):
                raise ValueError("Expected bearing in [-180, 180] deg and range in (0, 25] m")
            return values
        if bearing is not None or distance is not None:
            raise ValueError("Invisible target bearing/range must be None")
        return None

    def _remember(self, obs, target, pos, yaw):
        """Sample each new observation once, including during avoidance/braking.

        The API has no target elevation: slant range approximates horizontal range
        here, as in jev-drone. This is a search estimate, not a ground-truth position.
        Reuse the observation dict between sensor updates; in-place value changes
        also count as a new sample. Time advances once per successful act call.
        """
        history, velocity = self._history, self._target_velocity
        measurement = None if target is None else tuple(target)
        if target is not None and (obs is not self._observation or measurement != self._measurement):
            bearing, distance = target
            angle = yaw + np.deg2rad(bearing)
            point = pos[:2] + distance * np.array([np.cos(angle), np.sin(angle)])
            history = [(t, p) for t, p in history if self._time - t <= 1.2]
            velocity = velocity if history else np.zeros(2)
            history = history + [(self._time, point)]
            elapsed = self._time - history[0][0]
            if elapsed >= 0.4:
                speed = (point - history[0][1]) / elapsed
                norm = np.linalg.norm(speed)
                speed = speed * (1.6 / norm) if norm > 1.6 else speed
                velocity = 0.6 * velocity + 0.4 * speed
            if not np.isfinite(point).all() or not np.isfinite(velocity).all():
                raise ValueError("Target estimate is too large to represent")
        return history, velocity, measurement

    @staticmethod
    def _search_velocity(obs, live_yaw, forward_speed):
        """Keep the near-path reflex through the first visible search observation."""
        ahead = obs.get("path_ahead_m")
        sectors = obs.get("sector_range_m", {})
        if not isinstance(sectors, dict):
            raise ValueError("Search needs a sector range dict")
        ranges = np.asarray([ahead] + [sectors.get(k) for k in ("far_left", "left", "right", "far_right")], dtype=float)
        if ranges.shape != (5,) or not np.isfinite(ranges).all() or np.any((ranges < 0) | (ranges > 25)):
            raise ValueError("Search needs finite path/side ranges in [0, 25] m")
        lateral_speed = 0.0
        if ranges[0] < 2.2:
            left, right = min(ranges[1:3]), min(ranges[3:5])
            lateral_speed = (1 if left > right else -1) * 2.6 * min(1, max(left, right) / 3)
            forward_speed = min(forward_speed, 0.25) if ranges[0] > 1.3 else -0.8
        forward = np.array([np.cos(live_yaw), np.sin(live_yaw)])
        return forward_speed * forward + lateral_speed * np.array([-forward[1], forward[0]])

    def _search_command(self, obs, pos, live_yaw, history, velocity, search):
        """Jev-style moving sweep; cap extrapolation at five seconds."""
        heading = search[1]
        if history:
            t, point = history[-1]
            offset = point + velocity * min(self._time - t, 5.0) - pos[:2]
            if np.linalg.norm(offset) >= 0.5:
                heading = float(np.arctan2(offset[1], offset[0]))
        heading += 0.45 * np.sin(5.25 * (self._time - search[0]))
        speed = 2.4 * max(0, np.cos(heading - live_yaw))
        return self._search_velocity(obs, live_yaw, speed), heading

    def act(self, mv, obs, drone_state):
        """Return four motor thrusts using the team's maneuver/state interface."""
        if mv not in ("hold_course", "gap_left", "gap_right", "climb", "brake", "reacquire"):
            raise ValueError(f"Unknown maneuver: {mv!r}")
        if not isinstance(obs, dict):
            raise ValueError("Expected an observation dict")
        requested_search = mv == "reacquire"
        pos = PositionController._position(drone_state["pos"])
        rotation = np.empty(9)
        mujoco.mju_quat2Mat(rotation, AttitudeController._quaternion(drone_state["quat"]))
        live_yaw = float(np.arctan2(rotation[3], rotation[0]))
        height, yaw = self._height, self._yaw
        if height is None:
            height, yaw = float(pos[2]), live_yaw
        forward = np.array([np.cos(yaw), np.sin(yaw)])
        lane, climb = self._lane, self._climb
        backoff = self._backoff
        if mv != "brake" and (mv == "climb" or climb is not None):
            ranges = np.asarray([obs.get("path_ahead_m"), obs.get("free_ahead_above_m")], dtype=float)
            if ranges.shape != (2,) or not np.isfinite(ranges).all() or np.any((ranges < 0) | (ranges > 25)):
                raise ValueError("Climb needs finite path/above ranges in [0, 25] m")
            ahead, above = ranges
            if climb is None and ahead < 3.0 and above >= 3.0:
                climb = (pos.copy(), float(pos[:2] @ forward + ahead + 1.0), False)
                lane = pos[:2].copy()
            if climb is None:
                mv = "brake" if ahead < 3.0 else "hold_course"
            else:
                entry, clear_at, crossing = climb
                crossing = crossing or pos[2] >= height + 0.82
                climb = (entry, clear_at, crossing)
                if above < 3.0 and mv not in ("gap_left", "gap_right"):
                    mv = "brake"
                else:
                    if ahead <= 0.8 and backoff is None:
                        backoff = pos.copy()
                        backoff[:2] -= 0.5 * forward
                    if (backoff is not None and ahead >= 1.1 and pos[2] >= height + 0.82
                            and abs(float((pos[:2] - backoff[:2]) @ forward)) < 0.1):
                        backoff = None
                    if crossing and backoff is None and pos[:2] @ forward >= clear_at:
                        climb = None
                        mv = "hold_course" if mv == "climb" else mv
                    elif mv not in ("gap_left", "gap_right"):
                        mv = "climb"  # Retain altitude without suppressing lateral commands.
        try:
            target = self._target(obs)
        except (ValueError, TypeError):
            if mv in ("hold_course", "reacquire"):
                raise
            target = None  # Unusable target data must not prevent avoidance.
        history, target_velocity, measurement = self._remember(obs, target, pos, live_yaw)
        search, tracking_speed = None, None
        if mv in ("hold_course", "reacquire"):
            if target is not None:
                bearing, distance = target
                # Bearing is yaw-rate feedback, not an angle to add every call.
                # This bounds rotation even when a 3 Hz observation is reused.
                yaw += self._yaw_step * np.clip(bearing / 30, -1, 1)
                yaw = float((yaw + np.pi) % (2 * np.pi) - np.pi)
                if bearing != 0 or self._maneuver == "reacquire":
                    lane = pos[:2].copy()
                tracking_speed = np.clip((distance - 2) / 3, 0, 1.5) * max(0, np.cos(np.deg2rad(bearing)))
                mv = "hold_course"
            elif mv == "reacquire":
                search = (self._time, live_yaw) if self._search is None else self._search
                search_velocity, heading = self._search_command(obs, pos, live_yaw, history, target_velocity, search)
                error = (heading - yaw + np.pi) % (2 * np.pi) - np.pi
                yaw += np.clip(error, -self._search_yaw_step, self._search_yaw_step)
                yaw = float((yaw + np.pi) % (2 * np.pi) - np.pi)
        forward = np.array([np.cos(yaw), np.sin(yaw)])
        left = np.array([-forward[1], forward[0]])
        if mv == "brake":
            ctrl = self.position.brake(drone_state)
        elif mv == "reacquire":
            ctrl = self.position.velocity.act(search_velocity, height, drone_state, yaw)
            self.position.reset()
        else:
            if mv != self._maneuver and mv != "climb":
                offset = {"hold_course": 0, "gap_left": 1, "gap_right": -1}[mv]
                lane = pos[:2].copy() + offset * left
            with np.errstate(over="ignore", invalid="ignore"):
                lateral_error = float((lane - pos[:2]) @ left)
            if not np.isfinite(lateral_error):
                raise ValueError("Lateral position error is too large to represent")
            lateral_speed = np.clip(0.6 * lateral_error, -0.6, 0.6)
            forward_speed = 1.0 if mv == "hold_course" else 0.5 if mv == "climb" else 0.6
            if tracking_speed is not None:
                forward_speed = tracking_speed
            if climb is not None:
                anchor = backoff if backoff is not None else climb[0] if not climb[2] else None
                forward_speed = 0.5 if pos[2] >= height + 0.75 else 0.0
                if anchor is not None:
                    forward_speed = np.clip(0.6 * float((anchor[:2] - pos[:2]) @ forward), -0.6, 0.6)
            velocity = forward_speed * forward + lateral_speed * left
            if requested_search and mv == "hold_course":
                velocity = self._search_velocity(obs, live_yaw, forward_speed)
            target_height = height + 0.9 if climb is not None else height
            ctrl = self.position.velocity.act(velocity, target_height, drone_state, yaw)
            self.position.reset()  # Leaving brake allows a new anchor next time.
        # Commit targets only after the complete request has been validated.
        self._maneuver, self._lane, self._height, self._yaw = mv, lane, height, yaw
        self._climb = climb
        self._backoff = backoff
        self._search = search
        self._history, self._target_velocity = history, target_velocity
        self._observation, self._measurement = obs, measurement
        self._time += self._dt
        return ctrl
