"""Try real Chrome mouse and keyboard input against the hosted game."""
from pathlib import Path
import time

from playwright.sync_api import Error, sync_playwright

PROFILE = Path(__file__).resolve().parent / "chrome_control_profile"
GAME_URL = "https://game316009.konggames.com/gamez/0031/6009/live/index.html?kongregate_game_version=1685079302&kongregate_host=www.kongregate.com"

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


class GameControl:
    def __init__(self, page):
        self.page = page
        self.held = set()

    def game_frame(self):
        for frame in self.page.frames:
            try:
                if frame.evaluate("typeof window.GetWithArray === 'function' && !!document.querySelector('canvas')"):
                    return frame
            except Error:
                continue
        raise RuntimeError("Game frame not found. Start a game and wait for it to load.")

    def click_running_back(self):
        frame = self.game_frame()
        player = frame.evaluate(RUNNING_BACK)
        box = frame.locator("canvas").first.bounding_box()
        if player is None or box is None:
            raise RuntimeError("The game canvas or running back is not visible.")
        x, y = box["x"] + player["x"] * box["width"], box["y"] + player["y"] * box["height"]
        self.page.mouse.click(x, y, delay=70)
        return {"id": player["id"], "name": player["name"], "page_x": x, "page_y": y}

    def set_key(self, key, down):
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
            self.set_key(key, False)


def main():
    with sync_playwright() as playwright:
        # Separate profile: never point Playwright at the user's normal Chrome profile.
        context = playwright.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=False)
        page = context.pages[0] if context.pages else context.new_page()
        control = GameControl(page)
        try:
            page.goto(GAME_URL, wait_until="domcontentloaded")
            print("Start a match in the opened Chrome window. This profile has separate saves.")
            print("Commands: click, down w, up w, tap w, release, quit")
            while True:
                try:
                    parts = input("control> ").strip().lower().split()
                    if not parts:
                        continue
                    if parts == ["quit"]:
                        break
                    if parts == ["click"]:
                        print("Clicked:", control.click_running_back())
                    elif len(parts) == 2 and parts[0] in ("down", "up"):
                        control.set_key(parts[1], parts[0] == "down")
                    elif len(parts) == 2 and parts[0] == "tap":
                        control.set_key(parts[1], True)
                        time.sleep(0.15)
                        control.set_key(parts[1], False)
                    elif parts == ["release"]:
                        control.release_all()
                    else:
                        print("Use: click, down w, up w, tap w, release, quit")
                except (Error, RuntimeError, ValueError) as error:
                    print("Control failed:", error)
                except EOFError:
                    break
        finally:
            try:
                control.release_all()
            except Error:
                pass
            context.close()


if __name__ == "__main__":
    main()
