# Airport Eval layers (icing, turbulence, jet stream, tropopause, storm tops)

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

## Upper air (upper.py, same job)
Runs after `render.py`; if it fails, the icing and turbulence layers still publish.
- `ua_fNNN.json` (GFS forecast hours 0-48, every 3 h): 1 degree grids of tropopause flight level, jet core (max wind) flight level, speed and direction, for the Upper Air route side view.
- `jet_fNNN.png`: Web Mercator jet stream image (max wind 50 kt and up, arrows at 70 kt and up) for the Route Map.
- `tops.json`, `tops.png`: latest NOAA MRMS radar echo tops (18 dBZ), 15,000 ft and up.
- `manifest.json` gets `ua` and `tops` sections.
GFS changes every 6 hours: when the live site already has the newest cycle, its files are copied instead of made again.
Sources: NOAA GFS and MRMS on the NOAA Open Data AWS buckets (public domain). Awareness only.

## Tropics (tropics.py, same job)
Runs after `upper.py`; if it fails, everything else still publishes.
- `tropics.json`: active storms from the National Hurricane Center and Central Pacific Hurricane Center (NHC `CurrentStorms.json`,
  forecast advisories, cone KMZ, wind speed probability KMZ) and the Joint Typhoon Warning Center (warning texts from its RSS feed,
  suspect areas from ABPW/ABIO); NHC 7-day outlook areas (`gtwo_shapefiles.zip`); NHC recon plan of the day (Hurricane Hunters).
  Each storm has its forecast track with 34/50/64 kt wind radii by quadrant; NHC/CPHC storms also have the cone.
- `seas.json`: NWS offshore waters zones (outline from api.weather.gov, refreshed weekly) with the latest forecast periods and warnings
  (tgftp.nws.noaa.gov), for the OVERWATER panel.
- `manifest.json` gets `trop` and `seas` sections; problems are listed in `tropics.json` → `errs` and in the job log.
Sources: NOAA NHC/CPHC/NWS and U.S. Navy/Air Force JTWC, public. Regional centers (JMA, BoM, Météo-France, IMD) are linked in the app, not copied.

## Severe storms (storms.py, same job)

- `storms.json`: inputs for the page's one blended storm forecast (one level, None to Severe, and one sentence):
  SPC convective outlooks days 1 to 8 (categorical, tornado/wind/hail and severe probabilities), tornado and severe
  thunderstorm watches (NWS GIS watch/warning service, county areas), SPC mesoscale discussions with the chance of a watch
  and SPC's summary, SPC storm reports since 12Z, and NOAA MRMS 0.1° cells with hail in the last hour (MESH, inches) and
  the chance of lightning in the next 30 minutes.
- The page adds live NWS warning shapes itself, and fresher watches/MDs/reports from the Cloudflare helper's `/storm` when it has it.
- `manifest.json` gets a `storms` section; problems are listed in `storms.json` → `errs` and in the job log.

## WPC heavy-snow odds (wpc_snow.py, same job)
Runs before publishing; if it fails, the other layers still publish.
- `wpcsnow.json`: the NWS Weather Prediction Center chance of more than 4, 8 and 12 in of snow for days 1-3, as polygons
  (ftp.wpc.ncep.noaa.gov/shapefiles/ww). The page's blended snow forecast uses it to set the low and high ends of its snow range.
  Issued Sep 15 - May 15; off season the file is empty.

## GPS interference (gps.py, its own daily job: gps.yml)
Runs at 03:10Z (and 09:10Z if the day wasn't posted yet) and writes `gps.json` to the `gps` branch; the hourly job above copies it
into gh-pages each hour.
- Observed: adsb.lol's daily whole-sky history (github.com/adsblol/globe_history_YYYY, Open Database License 1.0), about 3 GB a day,
  read as a stream. For each 0.5° cell: aircraft seen airborne, and aircraft whose ADS-B navigation accuracy (NACp) was mostly under 8
  there or that lost GPS (readsb gpsOkBefore), minus one. 7-day masks of days at 2% and 10% or more. Aircraft that report bad accuracy
  everywhere all day are left out (their own equipment). Same method idea as GPSJam.org; the data is yesterday's, not live.
- EASA: the "impacted FIRs in the last 7 / 30 days" tables on EASA's GNSS outages page (SIB 2022-02), with the spoofing flag.
- The page blends these with U.S. GPS test NOTAMs (from the NOTAM database through the Worker's `/gps`) into one GPS level.
  Run it by hand: Actions → GPS interference (daily) → Run workflow (force = 1 redoes the day).

## Travel advisories (advisories.py, same job)
- `advisories.json`: U.S. State Department travel advisory level (1-4) per country (ISO code), with the link to the full advisory on
  travel.state.gov, the date State last changed it, and the previous level for 30 days after a change (for the app's chip and the
  Watch List alert). Read from the travel.state.gov RSS feed, with the State Department's consular data API as a fallback; country names
  matched with Natural Earth plus aliases (unmatched titles listed in `unk`). If both fail, the last file is kept with `err` set.
- Kept separate from the aviation conflict zones (`conflict.json`, FAA/EASA). Public domain (U.S. government).

## Detailed street map (streets branch)

`streets.py` (workflow `streets.yml`, daily check) turns Overture Maps into small vector files for the Detailed map on every 3D view:
airport detail files `d/<LID>.json` (U.S. runways 5,000 ft+, world 7,000 ft+; 1.5 NM around the field), 1° area cells `a/` and 4° enroute
cells `r/` for North America. It rebuilds only when Overture publishes a new release and force-pushes the `streets` branch, which the page
reads from raw.githubusercontent.com. Data: Overture Maps Foundation (CDLA-Permissive-2.0, ODbL: OpenStreetMap contributors).
