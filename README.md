# 🗂️ TidyDesk

Tidy, labelled boxes ("fences") for your Windows desktop, a bit like Stardock Fences. It's free and it's one Python file with no packages to install.

**Nothing is moved.** A fence only *shows* your files and shortcuts. They stay exactly where they are on disk, and quitting TidyDesk puts your desktop back how it was.

## What it does

| | |
|---|---|
| **Sorts your desktop on first run** | Apps and shortcuts, games, folders, documents and pictures each get their own fence, and anything else goes to the Inbox. |
| **Finds your games** | Picks up installed Steam games (with their real icons), plus the Steam, Epic, Battle.net and Ubisoft launchers if you have them. |
| **Keeps itself tidy** | Anything new you save to the desktop lands in the right fence by file type, or in the Inbox. |
| **Lives on the desktop** | Fences sit behind your normal windows and stay visible with Show Desktop (`Win+D`). |
| **Web links** | Add any website to a fence and it opens in your browser. |
| **Make it yours** | Rename fences, pick colours, resize them, roll them up into just a title bar, and choose icon size and see-through level. |

## Mouse controls

- **Double-click** an item to open it. **Right-click** it to open its location, copy its path or move it to another fence.
- **Drag** an item onto another fence to move it there.
- **Drag a fence's title** to move the fence, and **drag its corner** to resize it.
- **Double-click a fence title** to roll it up, and hover over it to peek inside.
- **Right-click a fence title** for the fence menu: rename, colour, sort, add files, folders or web links, or a new fence.
- **Double-click empty desktop** to hide or show every fence.

## Running it

You need Windows 10 or 11 and [Python](https://www.python.org/downloads/) 3.10 or newer. Tkinter comes with the normal installer.

```powershell
python tidydesk.pyw
```

Or just double-click `tidydesk.pyw`.

While TidyDesk is running, Windows' own desktop icons are hidden so you don't see everything twice. Choose **Quit TidyDesk** from the menu and they come straight back.

**Start it with Windows:** press `Win+R`, type `shell:startup`, and put a shortcut to `tidydesk.pyw` in the folder that opens.

Your layout is saved in `~\.tidydesk\config.json`. To start again from a fresh, auto-sorted layout, quit TidyDesk and delete `config.json` and `config.json.lastgood.json` from that folder.
