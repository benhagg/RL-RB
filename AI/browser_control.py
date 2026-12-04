"""Try real Chrome mouse and keyboard input against the hosted game."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import argparse
import json
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from playwright.sync_api import Error, sync_playwright
from reward import reward_from_play, turnover_penalty_for, yards_gained
from running_dqn import ACTIONS, Transition, encode_state

PROFILE = Path(__file__).resolve().parent / "chrome_control_profile"
SAVE_FILE = Path(__file__).resolve().parent / "savedata.ini"
OPTIONS_FILE = Path(__file__).resolve().parent / "optiondata.dat"
INJECT_FILE = Path(__file__).resolve().parent / "inject.js"
GAME_URL = "https://game316009.konggames.com/gamez/0031/6009/live/index.html?kongregate_game_version=1685079302&kongregate_host=www.kongregate.com"
BOOTSTRAP_URL = "https://game316009.konggames.com/__retrobowl_storage_bootstrap__"
SAVE_KEY = "RetroBowl.0.savedata.ini"
OPTIONS_KEY = "RetroBowl.0.optiondata.dat"

# Use the same GameMaker fields identified in the inspected game build.
RUNNING_BACK = r"""() => {
  if (typeof window.GetWithArray !== 'function') return null;
  const players = Object.values(window.GetWithArray(108) || {}).filter(p =>
    p && p.gmlposition === 2 && Number.isFinite(p.x) && Number.isFinite(p.y));
  if (players.length !== 1) throw Error(`Expected one running back, found ${players.length}`);
  const p = players[0], first = v => Array.isArray(v) ? v[0] : v;
  const b = window.g_pBuiltIn || {};
  const camera = first(window.view_camera ?? b.view_camera);
  let view;
  if (camera != null && ['camera_get_view_x', 'camera_get_view_y', 'camera_get_view_width', 'camera_get_view_height'].every(k => typeof window[k] === 'function')) {
    view = {x: camera_get_view_x(camera), y: camera_get_view_y(camera),
      width: camera_get_view_width(camera), height: camera_get_view_height(camera)};
  } else {
    view = {x: first(window.view_xview ?? b.view_xview), y: first(window.view_yview ?? b.view_yview),
      width: first(window.view_wview ?? b.view_wview), height: first(window.view_hview ?? b.view_hview)};
  }
  if (!Object.values(view).every(Number.isFinite) || view.width <= 0 || view.height <= 0)
    throw Error('Game camera view is unavailable');
  const x = (p.x - view.x) / view.width, y = (p.y - view.y) / view.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) throw Error('Running back is outside the visible game view');
  return {id: p.id, name: p.gmlpos_name, x, y};
}"""

RUNNING_OBSERVATION = r"""() => {
  if (typeof window.GetWithArray !== 'function') return null;
  const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
  const game = get(105).find(p => 'gmldown' in p);
  if (!game) return null;
  const offense = get(108), defense = get(109);
  const rb = offense.find(p => p.gmlposition === 2 && Number.isFinite(p.x) && Number.isFinite(p.y));
  if (!rb) return null;
  const ballId = window.global?.gmlmaster_ball;
  const ball = typeof ballId === 'number' ? get(ballId)[0] : null;
  const previous = window.__retroBowlDqnPositions || {};
  const now = performance.now(), elapsed = Math.max(0.001, (now - (previous.t || now)) / 1000);
  const velocity = p => {
    const old = previous[String(p.id)];
    return {vx: old ? (p.x - old.x) / elapsed : 0, vy: old ? (p.y - old.y) / elapsed : 0};
  };
  const next = {t: now};
  const player = (p, side) => {
    next[String(p.id)] = {x: p.x, y: p.y};
    const labelRole = typeof p.gmlpos_name === 'string' ? p.gmlpos_name.match(/\[([A-Z]+)\]/)?.[1] : null;
    const inferred = {1: 'QB', 2: 'RB', 3: 'TE', 4: 'WR', 5: 'OL'}[p.gmlposition] || 'UNKNOWN';
    return {id: p.id, x: p.x, y: p.y, ...velocity(p), side,
      role: side === 'defense' ? 'DEF' : (labelRole || inferred),
      position_code: p.gmlposition ?? null, gmlanim: p.gmlanim ?? null};
  };
  const runner = {...player(rb, 'offense'), has_ball: !!ball && ball.gmlholder === rb.id};
  const teammates = offense.filter(p => p.id !== rb.id && Number.isFinite(p.x) && Number.isFinite(p.y))
    .map(p => player(p, 'offense')).sort((a, b) => (a.position_code ?? 99) - (b.position_code ?? 99) || a.id - b.id);
  const defenders = defense.filter(p => Number.isFinite(p.x) && Number.isFinite(p.y))
    .map(p => player(p, 'defense')).sort((a, b) => (a.position_code ?? 99) - (b.position_code ?? 99) || a.id - b.id);
  window.__retroBowlDqnPositions = next;
  const offenseIds = new Set(offense.map(p => p.id));
  const defenseIds = new Set(defense.map(p => p.id));
  const holder = ball ? ball.gmlholder : null;
  const holderSide = offenseIds.has(holder) ? 'offense' : defenseIds.has(holder) ? 'defense' : null;
  return {
    runner, teammates, defenders, ball_holder_side: holderSide,
    game: {
      running_play: Boolean(game.gmlrunning_play), ball_dead: ball ? Boolean(ball.gmlis_dead) : null,
      ball_state: ball?.gmlstate ?? null, down: game.gmldown ?? null,
      yards_to_go: game.gmlyards ?? null,
      distance_to_goal: Number.isFinite(game.gmlscrimmage) ? 50 - game.gmlscrimmage : null,
      touchdowns: Number.isFinite(game.gmltouchdowns) ? game.gmltouchdowns : 0,
      snaps: game.gmlsnaps ?? null, possession: game.gmlpossession ?? null,
      drive_direction: game.gmldrivedir ?? 1
    }
  };
}"""


class SharedAgent:
    def request(self, path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request("http://127.0.0.1:8000/api/agent/" + path, data=data,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except (OSError, URLError) as error:
            raise RuntimeError(f"Shared trainer unavailable: {error}") from error

    def choose_action(self, state):
        return self.request("action", {"state": state})["action"]

    def remember_episode(self, transitions, reward, yards=None):
        return self.request("episode", {"reward": reward, "yards_gained": yards, "transitions": [
            {"state": item.state, "action": item.action, "next_state": item.next_state}
            for item in transitions]})

    def status(self):
        return self.request("status")


class GameControl:
    def __init__(self, page, instance="default"):
        self.page = page
        self.agent = SharedAgent()
        self.agent_enabled = True
        self.agent_episode = None
        self.held = set()
        self.last_drive_prompt = None
        self.drive_attempt_id = None
        self.drive_attempts = 0
        self.next_drive_attempt = 0.0
        self.last_instruction_prompt = None
        self.instruction_attempt_id = None
        self.instruction_attempts = 0
        self.next_instruction_attempt = 0.0
        self.last_conversion_prompt = None
        self.period_attempt_key = None
        self.period_attempts = 0
        self.next_period_attempt = 0.0
        self.ready_play_key = None
        self.ready_attempts = 0
        self.next_ready_attempt = 0.0
        self.startup_step = 0
        self.startup_next = None
        self.startup_after_reload = False

    def restart_at_result(self):
        """Watch GameMaker text drawing for the result heading and reload."""
        frame = self.game_frame()
        result = frame.evaluate(r"""() => {
          const names = ['draw_text', 'draw_text_ext', 'draw_text_transformed',
            'draw_text_ext_transformed', 'draw_text_colour', 'draw_text_color'];
          for (const name of names) {
            const original = window[name];
            if (typeof original !== 'function' || original.__rbResultHook) continue;
            const wrapped = function(...args) {
              if (args.some(value => typeof value === 'string' && value.trim().toUpperCase() === 'RESULT'))
                window.__rbResultSeenAt = performance.now();
              return original.apply(this, args);
            };
            wrapped.__rbResultHook = true;
            window[name] = wrapped;
          }
          return Number.isFinite(window.__rbResultSeenAt) &&
            performance.now() - window.__rbResultSeenAt < 1000;
        }""")
        if not result:
            return False
        self.release_all()
        self.agent_episode = None
        self.page.reload(wait_until="domcontentloaded")
        self.startup_step = 0
        self.startup_next = None
        self.startup_after_reload = True
        self.period_attempt_key = None
        self.ready_play_key = None
        return True

    def start_game_from_menu(self):
        """Advance the initial Continue and Play screens using bottom-right clicks."""
        if self.startup_step >= 2:
            return False
        frame = self.game_frame()
        in_match = frame.evaluate("""afterReload => Object.values(window.GetWithArray(105) || {})
          .some(p => p && 'gmldown' in p && (afterReload
            ? (p.gmlstate === 1 && p.gmlcomm_stage === 0 && p.gmlcomm_txt === 'GET READY!') ||
              (p.gmlstate === 2 && Boolean(p.gmlrunning_play))
            : (p.gmlstate === 1 || p.gmlstate === 2)))""", self.startup_after_reload)
        if in_match:
            self.startup_step = 2
            return False
        now = time.monotonic()
        if self.startup_next is None:
            self.startup_next = now + 10.0
            return False
        if now < self.startup_next:
            return False
        box = frame.locator("canvas").first.bounding_box()
        if box is None:
            raise RuntimeError("The game canvas is not visible.")
        self.page.mouse.click(box["x"] + box["width"] * 0.90,
                              box["y"] + box["height"] * 0.90, delay=70)
        self.startup_step += 1
        self.startup_next = time.monotonic() + 2.0
        print(f"Clicked startup {'Continue' if self.startup_step == 1 else 'Play'} position.")
        return False

    def game_frame(self):
        for frame in self.page.frames:
            try:
                if frame.evaluate("typeof window.GetWithArray === 'function' && !!document.querySelector('canvas')"):
                    return frame
            except Error:
                continue
        raise RuntimeError("Game frame not found. Start a game and wait for it to load.")

    def screen_status(self):
        frame = self.game_frame()
        return frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const game = get(105).find(p => 'gmldown' in p);
          const ballId = window.global?.gmlmaster_ball;
          const ball = typeof ballId === 'number' && ballId >= 0 ? get(ballId)[0] : null;
          return {
            url: location.href.split('?')[0],
            game: game ? {state: game.gmlstate, stage: game.gmlcomm_stage,
              text: game.gmlcomm_txt, proceed: game.gmlcomm_proceed,
              kickoff_button: game.gmlbtn_kickoff, down: game.gmldown,
              possession: game.gmlpossession, human_team: game.gmlhuman_team,
              running_play: game.gmlrunning_play, kicking: game.gmlkicking,
              scrimmage: game.gmlscrimmage, paused: game.gmlis_paused} : null,
            ball: ball ? {id: ball.id, state: ball.gmlstate, dead: ball.gmlis_dead, holder: ball.gmlholder} : null,
            offense: get(108).filter(p => p.gmlposition === 1 || p.gmlposition === 2)
              .map(p => ({id: p.id, position: p.gmlposition, x: p.x, y: p.y})),
            buttons: get(34).map(p => ({id: p.id, text: p.gmltext, label: p.gmltxt})),
            messages: get(80).map(p => p.gmltext).filter(Boolean)
          };
        }""")

    def click_running_back(self):
        frame = self.game_frame()
        player = frame.evaluate(RUNNING_BACK)
        box = frame.locator("canvas").first.bounding_box()
        if player is None or box is None:
            raise RuntimeError("The game canvas or running back is not visible.")
        x, y = box["x"] + player["x"] * box["width"], box["y"] + player["y"] * box["height"]
        self.page.mouse.click(x, y, delay=70)
        frame.evaluate("() => window.RetroBowlTelemetry?.noteAction?.('click_rb')")
        return {"id": player["id"], "name": player["name"], "page_x": x, "page_y": y}

    def start_ready_run(self):
        """Start a run after confirming the observed pre-play conditions."""
        frame = self.game_frame()
        ready = frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const game = get(105).find(p => 'gmldown' in p);
          if (!game || game.gmlstate !== 2 || game.gmlis_paused === true ||
              Boolean(game.gmlrunning_play) || Number(game.gmlkicking) !== 0) return null;
          const human = game.gmlhuman_team, possession = game.gmlpossession;
          if (!['number', 'boolean'].includes(typeof human) || !['number', 'boolean'].includes(typeof possession) ||
              ![0, 1].includes(Number(human)) || Number(possession) !== Number(human)) return null;
          const ordinaryDown = [1, 2, 3, 4].includes(game.gmldown);
          const twoPoint = game.gmldown === 6 && Number.isFinite(game.gmlscrimmage) &&
            Math.abs((50 - game.gmlscrimmage) - 2) < 0.1;
          if (!ordinaryDown && !twoPoint) return null;
          if (get(80).some(p => typeof p.gmltext === 'string' && p.gmltext.trim())) return null;
          const blocked = /^(1st down|2nd down|3rd down|4th down|Punt|Field Goal|1 pt|2 pt|Continue)$/;
          if (get(34).some(p => blocked.test(p.gmltext || ''))) return null;
          const ballId = window.global?.gmlmaster_ball;
          if (typeof ballId !== 'number' || ballId < 0) return null;
          const ball = get(ballId)[0];
          if (!ball || ball.gmlstate !== 0 || ball.gmlis_dead !== false) return null;
          const players = get(108);
          const qb = players.filter(p => p.gmlposition === 1);
          const rb = players.filter(p => p.gmlposition === 2 && Number.isFinite(p.x) && Number.isFinite(p.y));
          if (qb.length !== 1 || rb.length !== 1 || ball.gmlholder !== qb[0].id) return null;
          return {ball_id: ball.id, qb_id: qb[0].id, rb_id: rb[0].id, snaps: game.gmlsnaps, down: game.gmldown};
        }""")
        if ready is None:
            self.ready_play_key = None
            self.ready_attempts = 0
            return False
        key = (ready["ball_id"], ready["qb_id"], ready["rb_id"], ready.get("snaps"), ready["down"])
        if key != self.ready_play_key:
            self.ready_play_key = key
            self.ready_attempts = 0
            self.next_ready_attempt = time.monotonic() + 0.5
        if self.ready_attempts >= 3 or time.monotonic() < self.next_ready_attempt:
            return False
        self.ready_attempts += 1
        try:
            self.click_running_back()
            self.page.wait_for_timeout(300)
            started = frame.evaluate("""() => {
              const game = Object.values(window.GetWithArray(105) || {}).find(p => p && 'gmldown' in p);
              return !!game && Boolean(game.gmlrunning_play);
            }""")
            if started:
                return True
            failure = "the running play did not start"
        except (Error, RuntimeError, ValueError) as error:
            failure = str(error)
        self.next_ready_attempt = time.monotonic() + 0.5
        if self.ready_attempts >= 3:
            print(f"Could not start the running play after three attempts: {failure}. Start it manually.")
        return False

    def _set_key(self, key, down):
        key = key.lower()
        if key not in "wasd" or len(key) != 1:
            raise ValueError("Key must be w, a, s or d.")
        if down and key not in self.held:
            self.page.keyboard.down(key)
            self.held.add(key)
        elif not down and key in self.held:
            self.page.keyboard.up(key)
            self.held.remove(key)

    def release_all(self):
        for key in tuple(self.held):
            self._set_key(key, False)

    def tap(self, key, source="controller"):
        key = key.lower()
        if key not in ("w", "a", "s", "d"):
            raise ValueError("Key must be w, a, s or d.")
        self.game_frame().evaluate("({key, source}) => window.RetroBowlTelemetry?.noteAction?.('tap', key, source)",
                                   {"key": key, "source": source})
        self._set_key(key, True)
        try:
            time.sleep(0.15)
        finally:
            self._set_key(key, False)

    def running_observation(self):
        return self.game_frame().evaluate(RUNNING_OBSERVATION)

    def start_agent(self):
        self.agent_enabled = True
        print("Running DQN enabled.")

    def stop_agent(self):
        self.agent_enabled = False
        self.agent_episode = None
        print("Running DQN disabled; any unfinished play was discarded.")

    def agent_status(self):
        return {"enabled": self.agent_enabled, **self.agent.status(),
                "episode_actions": len(self.agent_episode["transitions"])
                if self.agent_episode else 0}

    def _finish_agent_episode(self, observation):
        episode = self.agent_episode
        if episode is None or episode["start_down"] == 6:
            self.agent_episode = None
            return
        game = observation.get("game") or {}
        turnover = episode.get("turnover_type")
        yards = None
        if turnover and turnover != "turnover_on_downs":
            reward = -turnover_penalty_for(turnover)
        else:
            try:
                reward = reward_from_play(
                    episode["start_distance"], game.get("distance_to_goal"),
                    episode["start_touchdowns"], int(game.get("touchdowns", 0)),
                )
                end_distance = 0.0 if int(game.get("touchdowns", 0)) > episode["start_touchdowns"] else game.get("distance_to_goal")
                yards = yards_gained(episode["start_distance"], end_distance)
            except (TypeError, ValueError):
                print("Running DQN skipped a play with unavailable yardage or touchdown data.")
                self.agent_episode = None
                return
        if episode["transitions"]:
            self.agent.remember_episode(episode["transitions"], reward, yards)
        self.agent_episode = None
        if episode["transitions"]:
            print(f"Running DQN learned from {len(episode['transitions'])} actions; reward={reward:.1f}.")

    def agent_step(self):
        if not self.agent_enabled:
            return
        observation = self.running_observation()
        if not observation:
            return
        game = observation.get("game") or {}
        episode = self.agent_episode
        if episode:
            if observation.get("ball_holder_side") == "defense":
                episode["turnover_type"] = "fumble"
            if game.get("ball_dead") is True:
                episode["dead_ball"] = True
            if episode.get("dead_ball"):
                changed_possession = game.get("possession") != episode["start_possession"]
                changed_snaps = (game.get("snaps") is not None and episode["start_snaps"] is not None
                                 and game["snaps"] != episode["start_snaps"])
                scored = int(game.get("touchdowns", 0)) > episode["start_touchdowns"]
                if scored:
                    self._finish_agent_episode(observation)
                    return
                if changed_possession and episode["start_down"] == 4 and not episode.get("turnover_type"):
                    episode["turnover_type"] = "turnover_on_downs"
                elif changed_possession and not episode.get("turnover_type"):
                    episode["turnover_type"] = "fumble"
                if changed_possession or changed_snaps:
                    self._finish_agent_episode(observation)
                    return
        if not game.get("running_play") or game.get("ball_dead") is not False or not observation["runner"].get("has_ball"):
            return
        if self.agent_episode is None:
            self.agent_episode = {
                "start_distance": game.get("distance_to_goal"),
                "start_touchdowns": int(game.get("touchdowns", 0)),
                "start_down": game.get("down"), "start_possession": game.get("possession"),
                "start_snaps": game.get("snaps"), "transitions": [], "dead_ball": False,
                "turnover_type": None,
            }
        state = encode_state(observation)
        action_index = self.agent.choose_action(state)
        action = ACTIONS[action_index]
        if action == "wait":
            self.game_frame().evaluate("() => window.RetroBowlTelemetry?.noteAction?.('wait', null, 'model_v2')")
            time.sleep(0.15)
        else:
            self.tap(action, source="model_v2")
        next_observation = self.running_observation()
        if next_observation:
            self.agent_episode["transitions"].append(Transition(
                state=state, action=action_index, reward=0.0,
                next_state=encode_state(next_observation), done=False,
            ))
            if next_observation.get("ball_holder_side") == "defense":
                self.agent_episode["turnover_type"] = "fumble"
            next_game = next_observation.get("game") or {}
            if next_game.get("ball_dead") is True:
                self.agent_episode["dead_ball"] = True

    def continue_drive(self):
        """Select the observed play option on punt or field-goal prompts."""
        frame = self.game_frame()
        prompt = frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const message = get(80).map(p => p.gmltext).find(text =>
            typeof text === 'string' && /^Play (1st|2nd|3rd|4th) down or (punt|go for field goal)\\?$/.test(text));
          if (!message) return null;
          const match = message.match(/^Play (1st|2nd|3rd|4th) down or (punt|go for field goal)\\?$/);
          const buttons = get(34);
          const button = buttons.find(p => p.gmltext === `${match[1]} down`);
          const alternate = match[2] === 'punt' ? 'Punt' : 'Field Goal';
          return button && buttons.some(p => p.gmltext === alternate) ? {id: button.id, label: button.gmltext} : null;
        }""")
        if prompt is None:
            self.last_drive_prompt = None
            self.drive_attempt_id = None
            self.drive_attempts = 0
            return False
        if prompt["id"] == self.last_drive_prompt:
            return False
        if prompt["id"] != self.drive_attempt_id:
            self.drive_attempt_id = prompt["id"]
            self.drive_attempts = 0
            self.next_drive_attempt = time.monotonic() + 0.5
        if self.drive_attempts >= 3 or time.monotonic() < self.next_drive_attempt:
            return False
        box = frame.locator("canvas").first.bounding_box()
        if box is None:
            raise RuntimeError("The game canvas is not visible.")
        # Measured from the successful click on a 1280 x 720 game canvas.
        self.page.mouse.click(box["x"] + box["width"] * (439.2 / 1280),
                              box["y"] + box["height"] * (640 / 720), delay=70)
        self.drive_attempts += 1
        self.page.wait_for_timeout(300)
        still_visible = frame.evaluate("""id => {
          const buttons = Object.values(window.GetWithArray(34) || {}).filter(Boolean);
          return buttons.some(p => p.id === id && /^(1st|2nd|3rd|4th) down$/.test(p.gmltext));
        }""", prompt["id"])
        if not still_visible:
            self.last_drive_prompt = prompt["id"]
            return True
        self.next_drive_attempt = time.monotonic() + 0.5
        if self.drive_attempts >= 3:
            print("Play-choice prompt is still visible after three clicks; choose the down manually.")
        return False

    def continue_throw_instruction(self):
        """Dismiss the observed bullet-throw instruction once per prompt."""
        frame = self.game_frame()
        prompt = frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const text = get(80).some(p => typeof p.gmltext === 'string' && p.gmltext.startsWith('BULLET THROW!'));
          const button = get(34).find(p => p.gmltext === 'Continue');
          return text && button ? {id: button.id} : null;
        }""")
        if prompt is None:
            self.last_instruction_prompt = None
            self.instruction_attempt_id = None
            self.instruction_attempts = 0
            return False
        if prompt["id"] == self.last_instruction_prompt:
            return False
        if prompt["id"] != self.instruction_attempt_id:
            self.instruction_attempt_id = prompt["id"]
            self.instruction_attempts = 0
            self.next_instruction_attempt = time.monotonic() + 0.5
        if self.instruction_attempts >= 3 or time.monotonic() < self.next_instruction_attempt:
            return False
        box = frame.locator("canvas").first.bounding_box()
        if box is None:
            raise RuntimeError("The game canvas is not visible.")
        self.page.mouse.click(box["x"] + box["width"] * (972 / 1280),
                              box["y"] + box["height"] * (650.4 / 720), delay=70)
        self.instruction_attempts += 1
        self.page.wait_for_timeout(300)
        still_visible = frame.evaluate("""id => {
          const get = n => Object.values(window.GetWithArray(n) || {}).filter(Boolean);
          return get(80).some(p => typeof p.gmltext === 'string' && p.gmltext.startsWith('BULLET THROW!')) &&
            get(34).some(p => p.id === id && p.gmltext === 'Continue');
        }""", prompt["id"])
        if not still_visible:
            self.last_instruction_prompt = prompt["id"]
            return True
        self.next_instruction_attempt = time.monotonic() + 1.0
        if self.instruction_attempts >= 3:
            print("Bullet-throw instruction is still visible after three clicks; dismiss it manually.")
        return False

    def choose_two_point_conversion(self):
        """Choose two points on the observed post-touchdown prompt."""
        frame = self.game_frame()
        prompt = frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const message = get(80).some(p => p.gmltext === '1 or 2 point conversion?');
          const buttons = get(34);
          const two = buttons.find(p => p.gmltext === '2 pt');
          return message && two && buttons.some(p => p.gmltext === '1 pt') ? {id: two.id} : null;
        }""")
        if prompt is None:
            self.last_conversion_prompt = None
            return False
        if prompt["id"] == self.last_conversion_prompt:
            return False
        box = frame.locator("canvas").first.bounding_box()
        if box is None:
            raise RuntimeError("The game canvas is not visible.")
        # The 2 pt button occupies the same right-hand position as Punt in the observed layout.
        self.page.mouse.click(box["x"] + box["width"] * (807.2 / 1280),
                              box["y"] + box["height"] * (640 / 720), delay=70)
        self.last_conversion_prompt = prompt["id"]
        return True

    def continue_period_screen(self):
        """Continue observed kickoff, quarter, halftime, and game-over screens."""
        frame = self.game_frame()
        prompt = frame.evaluate("""() => {
          const get = id => Object.values(window.GetWithArray(id) || {}).filter(Boolean);
          const game = get(105).find(p => 'gmldown' in p);
          if (!game || game.gmlstate !== 1 || ![false, 0].includes(game.gmlcomm_proceed)) return null;
          const messages = ['End of 1st quarter', 'End of 1st half', 'End of 3rd quarter', 'Game over'];
          const period = game.gmlcomm_stage === 13 && messages.includes(game.gmlcomm_txt);
          const kickoff = game.gmlcomm_stage === 0 && game.gmlcomm_txt === 'GET READY!';
          if (!period && !kickoff) return null;
          const buttons = get(34).filter(p => ['Continue', 'Kick Off'].includes(p.gmltxt));
          const button = buttons.find(p => p.id === game.gmlbtn_kickoff) || (buttons.length === 1 ? buttons[0] : null);
          return period || kickoff ? {id: button?.id ?? null, message: game.gmlcomm_txt, stage: game.gmlcomm_stage} : null;
        }""")
        if prompt is None:
            self.period_attempt_key = None
            self.period_attempts = 0
            return False
        key = (prompt["id"], prompt["message"])
        if key != self.period_attempt_key:
            self.period_attempt_key = key
            self.period_attempts = 0
            self.next_period_attempt = time.monotonic() + 0.5
        if self.period_attempts >= 3 or time.monotonic() < self.next_period_attempt:
            return False
        box = frame.locator("canvas").first.bounding_box()
        if box is None:
            raise RuntimeError("The game canvas is not visible.")
        self.page.mouse.click(box["x"] + box["width"] * (626.4 / 1280),
                              box["y"] + box["height"] * (537.6 / 720), delay=70)
        self.period_attempts += 1
        self.page.wait_for_timeout(300)
        still_visible = frame.evaluate("""expected => {
          const game = Object.values(window.GetWithArray(105) || {}).find(p => p && 'gmldown' in p);
          return !!game && game.gmlstate === 1 && game.gmlcomm_stage === expected.stage &&
            game.gmlcomm_txt === expected.message && [false, 0].includes(game.gmlcomm_proceed);
        }""", {"message": prompt["message"], "stage": prompt["stage"]})
        if not still_visible:
            return True
        self.next_period_attempt = time.monotonic() + 0.5
        if self.period_attempts >= 3:
            print(f"{prompt['message']} screen is still visible after three clicks; continue manually.")
        return False


def main():
    parser = argparse.ArgumentParser(description="Run a Retro Bowl controller instance.")
    parser.add_argument("--instance", default="default", help="Unique instance name (letters, numbers, hyphens or underscores).")
    args = parser.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", args.instance):
        parser.error("Instance name must contain only letters, numbers, hyphens or underscores (maximum 40 characters).")
    profile = PROFILE if args.instance == "default" else PROFILE.parent / f"chrome_control_profile_{args.instance}"
    try:
        with SAVE_FILE.open("r", encoding="utf-8", newline="") as handle:
            save_text = handle.read()
    except OSError as error:
        raise SystemExit(f"Could not read {SAVE_FILE}: {error}") from error
    try:
        options_text = OPTIONS_FILE.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SystemExit(f"Could not read {OPTIONS_FILE}: {error}") from error
    try:
        inject_source = INJECT_FILE.read_text(encoding="utf-8")
    except OSError as error:
        raise SystemExit(f"Could not read {INJECT_FILE}: {error}") from error
    with sync_playwright() as playwright:
        # Separate profile: never point Playwright at the user's normal Chrome profile.
        context = playwright.chromium.launch_persistent_context(str(profile), channel="chrome", headless=False)
        page = context.pages[0] if context.pages else context.new_page()
        control = GameControl(page, args.instance)
        try:
            # Fulfil a local bootstrap page on the game's origin so localStorage
            # is populated before any game scripts have a chance to run.
            page.route(BOOTSTRAP_URL, lambda route: route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>Loading game</title>"))
            page.goto(BOOTSTRAP_URL, wait_until="domcontentloaded")
            page.evaluate("({key, value}) => localStorage.setItem(key, value)", {"key": SAVE_KEY, "value": save_text})
            page.evaluate("({key, value}) => localStorage.setItem(key, value)", {"key": OPTIONS_KEY, "value": options_text})
            page.unroute(BOOTSTRAP_URL)
            print(f"Instance {args.instance}: loaded {SAVE_FILE.name} into {SAVE_KEY} in its Playwright profile.")
            print(f"Loaded {OPTIONS_FILE.name} into {OPTIONS_KEY}.")
            context.add_init_script(script=(
                "if (location.hostname === 'game316009.konggames.com' && "
                "location.pathname === '/gamez/0031/6009/live/index.html') {\n"
                + inject_source + "\n}"
            ))
            print("Telemetry will start automatically when the game loads.")
            page.goto(GAME_URL, wait_until="domcontentloaded")
            print("Start a match in the opened Chrome window. This profile has separate saves.")
            print("Running DQN enabled using the shared server model. Use `ai stop` for manual control; `ai status` shows progress.")
            print("Commands: click rb, tap <w|a|s|d>, ai start, ai stop, ai status, status, quit")
            commands = Queue()

            def read_commands():
                while True:
                    try:
                        command = input("control> ")
                    except EOFError:
                        commands.put("quit")
                        return
                    commands.put(command)
                    if command.strip().lower() == "quit":
                        return

            Thread(target=read_commands, daemon=True).start()
            handler_errors = {}
            while True:
                try:
                    if page.is_closed():
                        break
                    handlers = (
                        ("result screen", control.restart_at_result, "Result screen detected; reloaded game."),
                        ("startup", control.start_game_from_menu, "Started game."),
                        ("play choice", control.continue_drive, "Selected another down."),
                        ("instruction", control.continue_throw_instruction, "Dismissed bullet-throw instruction."),
                        ("conversion", control.choose_two_point_conversion, "Selected two-point conversion."),
                        ("period screen", control.continue_period_screen, "Continued period screen."),
                        ("running play", control.start_ready_run, None),
                    )
                    for name, handler, message in handlers:
                        try:
                            if handler() and message:
                                print(message)
                            handler_errors.pop(name, None)
                        except (Error, RuntimeError) as error:
                            detail = str(error).splitlines()[0]
                            if detail != "Game frame not found. Start a game and wait for it to load." and handler_errors.get(name) != detail:
                                print(f"{name} handler failed: {detail}")
                                handler_errors[name] = detail
                    if control.agent_enabled:
                        try:
                            control.agent_step()
                            handler_errors.pop("running agent", None)
                        except (Error, RuntimeError, TypeError, ValueError) as error:
                            detail = str(error).splitlines()[0]
                            if handler_errors.get("running agent") != detail:
                                print(f"running agent failed: {detail}")
                                handler_errors["running agent"] = detail
                    try:
                        parts = commands.get_nowait().strip().lower().split()
                    except Empty:
                        page.wait_for_timeout(200)
                        continue
                    if not parts:
                        continue
                    if parts == ["quit"]:
                        break
                    if parts in (["ai", "start"], ["start", "ai"]):
                        control.start_agent()
                    elif parts in (["ai", "stop"], ["stop", "ai"]):
                        control.stop_agent()
                    elif parts == ["ai", "status"]:
                        print("Running agent:", control.agent_status())
                    elif parts in (["click"], ["click", "rb"]):
                        print("Clicked:", control.click_running_back())
                    elif parts == ["status"]:
                        print("Screen status:", control.screen_status())
                    elif len(parts) == 2 and parts[0] == "tap":
                        control.tap(parts[1])
                    else:
                        print("Use: click rb, tap <w|a|s|d>, ai start|stop|status, status, quit")
                except (Error, RuntimeError, ValueError) as error:
                    print("Control failed:", error)
        finally:
            try:
                control.release_all()
            except Error:
                pass
            context.close()


if __name__ == "__main__":
    main()
