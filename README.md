# Airport Eval layers (icing and turbulence)

An hourly GitHub job for Code450 Airport Eval. It downloads NOAA's 3 km icing (IFI) and turbulence (GTG) forecasts
(NOAA/NCEP DAFS, public domain) and publishes small map images and grids on this repo's GitHub Pages site,
which the Route Map and the Clouds & Icing route check read. Awareness only, not for flight planning.

## Set up (about 10 minutes, once)
1. On GitHub, create a new **public** repository named exactly **airport-eval-layers** under `code450com`
   (public repos get free Actions minutes; the page expects this name).
2. Upload `render.py` and `README.md`. Then add the workflow: **Add file → Create new file**, name it
   `.github/workflows/layers.yml` and paste the contents of `layers.yml` from the zip (drag-and-drop skips the hidden `.github` folder).
3. **Settings → Actions → General → Workflow permissions**: choose **Read and write permissions**. Save.
4. **Actions** tab → *Icing and turbulence layers* → **Run workflow**. Wait for the green check (a few minutes).
5. **Settings → Pages**: Source **Deploy from a branch**, branch **gh-pages**, folder **/ (root)**. Save.
6. After a minute, https://code450com.github.io/airport-eval-layers/manifest.json should show the forecast times.
From then on it runs every hour by itself. If a run fails, open it and send the log.

## What it writes (branch gh-pages, replaced each hour)
- `manifest.json`: cycle, valid times, altitude bands, file names
- `ice_fNNN_B.png`, `turb_fNNN_B.png`: transparent Web Mercator images per altitude band
- `ice_fNNN.json`, `turb_fNNN.json`: 0.5° grids by altitude for the route side view
