# Retro-Bowl Reinforcement Learning
This project is attempting to teach a ML model how to play retro bowl.

go to this url
https://game316009.konggames.com/gamez/0031/6009/live/index.html?kongregate_game_version=1685079302&kongregate_host=www.kongregate.com

## Editing a College Retro Bowl save

1. Open `save-editor.html` in Chrome.
2. Choose **Load save file** and select your `savedata.ini` or `savedata2.ini` file.
3. Edit player positions and skills on the player cards. Open **All record fields** to edit other stored player values. The buttons above the roster can max skills, morale, condition, and grades, or reset injuries.
4. Choose **Export edited save**. This downloads a new INI file and leaves the original untouched.
5. Open the Retro Bowl game tab, open DevTools with **F12**, and select **Console**. Paste and run the command below, then choose the exported INI file in the file picker. The game reloads with the imported save.

Back up your save before importing. Run the command in the Retro Bowl tab whose save you want to replace.

```js
(async () => {
  const [fileHandle] = await showOpenFilePicker({
    types: [{ description: "Retro Bowl save", accept: { "text/plain": [".ini"] } }]
  });

  const saveText = await (await fileHandle.getFile()).text();
  const saveKey = Object.keys(localStorage).find(key =>
    localStorage.getItem(key)?.includes("[savegame]")
  );

  if (!saveKey) throw new Error("Could not find the Retro Bowl save entry.");

  localStorage.setItem(saveKey, saveText);
  location.reload();
})();
```
