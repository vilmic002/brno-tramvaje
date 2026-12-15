# Brno tram departures

Scheduled departures for every Brno tram stop, built from the IDS JMK GTFS feed (https://kordis-jmk.cz/gtfs/gtfs.zip) for an iPhone widget. Times are timetable times, without delays.

- `build.py` writes `docs/stops.json` (every tram stop with its place and lines) and `docs/s/<stop id>.json` (each line's departures toward and away from the centre, for the next 150 days).
- `.github/workflows/build.yml` rebuilds the data every Monday and can be run by hand under Actions.
- GitHub Pages serves `docs/` at https://vilmic002.github.io/brno-tramvaje/.

Run it locally: `python build.py` (downloads the feed) or `python build.py path/to/gtfs.zip`.
