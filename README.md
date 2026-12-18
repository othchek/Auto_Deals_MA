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

Linux only: `deploy/install.sh` runs it in the background all the time, even after a restart.
