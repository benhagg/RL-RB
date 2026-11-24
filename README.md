# Retro-Bowl
Retro Bowl is a Retro Football game with...
<br><br>
-Multiple save files, 
<br>
-Kickoffs 
<br>
-and more. 
<br><br>
You cant play this if you download it so host to an webpage (vercel, netlify, etc) or download it at this other <a href="https://github.com/CAPPRIME/Retro-Bowl-Download">repository</a><br>
Have fun <br>
[![Deploy with Vercel](https://binbashbanana.github.io/deploy-buttons/buttons/remade/vercel.svg)](https://vercel.com/new/clone?repositoryurl=https://github.com/CAPPRIME/Retro-Bowl)
<br>
Note: I DID NOT MAKE THIS GAME

## Editing a Retro Bowl save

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
