# Auto Deals MA

Car ads from **Avito.ma** and **Facebook Marketplace** in one list you can filter, on your own computer.

## Install (once)

1. Install **uv**:
   - Mac / Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

   Then close and reopen the terminal.

2. Download the project and install it:

   ```bash
   git clone https://github.com/othchek/Auto_Deals_MA.git
   cd Auto_Deals_MA
   uv sync
   uv run playwright install chromium
   ```

## Use it

```bash
uv run autodeals serve
```

Open **http://127.0.0.1:8766** in your browser. It starts fetching ads right away: the first cars
appear within a few minutes. Everything is saved, so next time you start it you see what it already found
while it fetches the new ads.

Leave the terminal open: while it runs, it fetches new ads by itself (Avito every 6 hours, Facebook every 12 hours).
Press `Ctrl+C` to stop it.

### Facebook (optional)

To get Facebook Marketplace ads too, log in once:

```bash
uv run autodeals login-facebook
```

A browser window opens. Log in to Facebook yourself, then close the window. That's it.
Your login stays on your computer, in the `browser-profile` folder. Don't share that folder.

## Other commands

```bash
uv run autodeals scrape        # fetch new ads now, without the page
uv run autodeals status        # when each city was last fetched
```

## Start it automatically with the PC (optional)

Then you never have to type `uv run autodeals serve`: it starts when you log in and keeps fetching ads
while the PC is on. Just open **http://127.0.0.1:8766** whenever you want.

**Windows**

1. Press `Win + R`, type `shell:startup` and press Enter. A folder opens.
2. In that folder, create a text file named `autodeals.bat` (check the name doesn't end in `.txt`) containing
   these two lines, with the real path of your `Auto_Deals_MA` folder:

   ```bat
   cd /d C:\Users\YOU\Auto_Deals_MA
   uv run autodeals serve
   ```

A terminal window opens each time you log in: leave it open (you can minimise it).
To stop starting it automatically, delete `autodeals.bat` from that folder.

**Mac**

1. In the `Auto_Deals_MA` folder, create a file named `autodeals.command` containing:

   ```bash
   cd ~/Auto_Deals_MA
   uv run autodeals serve
   ```

   (change `~/Auto_Deals_MA` if you cloned it somewhere else), then make it runnable once, in a terminal:
   `chmod +x ~/Auto_Deals_MA/autodeals.command`
2. Open **System Settings > General > Login Items**, click **+** and choose `autodeals.command`.

A Terminal window opens each time you log in: leave it open. To stop, remove it from Login Items.

**Linux**

```bash
deploy/install.sh      # runs in the background, no window; starts each time you log in
deploy/uninstall.sh    # to remove it (your cars and Facebook login are kept)
```

Only one copy can run at a time: if it already starts with the PC, don't also run `uv run autodeals serve`.
