"""Builds tram departure files for every Brno tram stop from the IDS JMK GTFS feed.

Output (docs/):
  stops.json, bus.json, night.json   [{id, n (name), a (lat), o (lon), l (lines)}] of the stops of trams, city buses and trolleybuses, night lines
  s/<id>.json, b/<id>.json, n/<id>.json   one stop and one kind of line:         {n, start, days, lines: [{l, dirs: [{k: "in"|"out"|"a"|"b", h (headsign), p: [variants], d: day map}]}]}
A variant is the minutes of the departures of one day, 2 chars each in base 64 (minute of the service day, may be >= 1440).
d holds 1 char per day from start: the index of that day's variant, base 64.
k: "in" still reaches the centre (stops within 700 m of náměstí Svobody), "out" does not; at stops in the centre "a" and "b" are the 2 directions by headsign.
c: the compass direction from the stop to the terminus (N, NE, E, SE, S, SW, W, NW).
r: the stops of the most common trip, each [name, minutes from the departure here] (negative before it); i: the index of this stop in r.
A line direction that has fewer than MIN_TRIPS departures on every day (runs to and from the depot) is left out.

Usage: python build.py [path to gtfs.zip or folder]   (default: downloads the feed)
"""
import csv, collections, datetime, io, json, math, os, shutil, sys, urllib.request, zipfile

FEED = "https://kordis-jmk.cz/gtfs/gtfs.zip"
CENTRE = (49.19475, 16.60837)   # náměstí Svobody
CENTRE_RADIUS = 700             # metres: stops this close count as in the centre (Hlavní nádraží, Česká, Malinovského náměstí)
DAYS = 150                      # days ahead to publish
MIN_TRIPS = 12                  # departures a day, at most, below which a line direction is a depot run
A = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

def dist(a, b):
    dy = (a[0] - b[0]) * 111320
    dx = (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)

def compass(a, b):
    dy = b[0] - a[0]
    dx = (b[1] - a[1]) * math.cos(math.radians(a[0]))
    deg = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg + 22.5) // 45) % 8]

def open_feed(src):
    if src and os.path.isdir(src):
        return lambda f: open(os.path.join(src, f), encoding="utf-8-sig")
    data = open(src, "rb").read() if src else urllib.request.urlopen(FEED, timeout=120).read()
    z = zipfile.ZipFile(io.BytesIO(data))
    return lambda f: io.TextIOWrapper(z.open(f), encoding="utf-8-sig")

# The 3 kinds of line: folder of the stop files, index file, which routes, least departures a day of a direction.
def is_city_bus(r):
    n = r["route_short_name"]
    return r["route_type"] in ("3", "800") and ((n.isdigit() and int(n) < 100) or n[:1] in ("E", "x", "š"))
MODES = [
    ("s", "stops.json", lambda r: r["route_type"] == "0" and r["route_short_name"].isdigit(), MIN_TRIPS),   # trams
    ("b", "bus.json", is_city_bus, 4),                                                                    # city buses and trolleybuses
    ("n", "night.json", lambda r: r["route_short_name"].startswith("N"), 3),                              # night lines
]

def line_key(l):
    digits = "".join(c for c in l if c.isdigit())
    return (int(digits) if digits else 0, l)

def main():
    op = open_feed(sys.argv[1] if len(sys.argv) > 1 else None)
    rd = lambda f: csv.DictReader(op(f))
    all_routes = list(rd("routes.txt"))
    mode_of = {}
    for folder, _, keep_route, _ in MODES:
        for r in all_routes:
            if r["route_id"] not in mode_of and keep_route(r):
                mode_of[r["route_id"]] = folder
    routes = {r["route_id"]: r for r in all_routes if r["route_id"] in mode_of}
    trips = {t["trip_id"]: t for t in rd("trips.txt") if t["route_id"] in routes}
    stops = {s["stop_id"]: s for s in rd("stops.txt")}
    station = lambda sid: stops[sid]["parent_station"] or sid
    seqs = collections.defaultdict(list)
    for st in rd("stop_times.txt"):
        if st["trip_id"] in trips:
            h, m, _ = map(int, st["departure_time"].split(":"))
            ah, am, _ = map(int, st["arrival_time"].split(":"))
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], h * 60 + m, st["pickup_type"], ah * 60 + am))
    cal = {c["service_id"]: c for c in rd("calendar.txt")}
    exc = collections.defaultdict(dict)
    for c in rd("calendar_dates.txt"):
        exc[c["service_id"]][c["date"]] = c["exception_type"]
    def active(svc, d):
        ds = d.strftime("%Y%m%d")
        if ds in exc[svc]:
            return exc[svc][ds] == "1"
        c = cal.get(svc)
        return bool(c) and c["start_date"] <= ds <= c["end_date"] and c[["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][d.weekday()]] == "1"
    start = datetime.date.today()
    days = [start + datetime.timedelta(n) for n in range(DAYS)]
    out = "docs"
    name = lambda k: stops[k]["stop_name"]

    for folder, index_file, _, min_trips in MODES:
        mine = {tid: l for tid, l in seqs.items() if mode_of[trips[tid]["route_id"]] == folder}
        # Stations of this kind of line, with the mean place of their platforms.
        places = collections.defaultdict(list)
        for l in mine.values():
            for _, sid, _, _, _ in l:
                places[station(sid)].append((float(stops[sid]["stop_lat"]), float(stops[sid]["stop_lon"])))
        pos = {k: (sum(p[0] for p in v) / len(v), sum(p[1] for p in v) / len(v)) for k, v in places.items()}
        central = lambda k: dist(pos[k], CENTRE) < CENTRE_RADIUS

        deps = collections.defaultdict(list)   # (station, line, label) -> [(service, minute)]
        heads = collections.defaultdict(collections.Counter)
        ends = collections.defaultdict(collections.Counter)   # where the trips of a direction end
        patterns, pattern_id = [], {}   # the stops of a trip with their arrival minutes from its start
        routes_at = collections.defaultdict(collections.Counter)   # (station, line, label) -> (pattern, index of the station in it)
        for tid, l in mine.items():
            l.sort()
            t = trips[tid]
            line = routes[t["route_id"]]["route_short_name"]
            pat = tuple((station(x[1]), x[4] - l[0][2]) for x in l)
            if pat not in pattern_id:
                pattern_id[pat] = len(patterns); patterns.append(pat)
            for i in range(len(l) - 1):
                _, sid, dep, pickup, _ = l[i]
                if pickup == "1":
                    continue
                here = station(sid)
                if central(here):
                    label = "d" + t["direction_id"]
                else:   # toward the centre when the trip still reaches a stop in it
                    label = "in" if any(central(station(x[1])) for x in l[i + 1:]) else "out"
                deps[(here, line, label)].append((t["service_id"], dep))
                heads[(here, line, label)][t["trip_headsign"]] += 1
                ends[(here, line, label)][station(l[-1][1])] += 1
                routes_at[(here, line, label)][(pattern_id[pat], i, dep - l[0][2])] += 1

        services = {s for v in deps.values() for s, _ in v}
        on = [{s for s in services if active(s, d)} for d in days]
        shutil.rmtree(os.path.join(out, folder), ignore_errors=True)
        os.makedirs(os.path.join(out, folder), exist_ok=True)
        by_station = collections.defaultdict(lambda: collections.defaultdict(list))
        for (k, line, label) in deps:
            by_station[k][line].append(label)
        index = []
        for k, lines in sorted(by_station.items(), key=lambda x: name(x[0])):
            entry = {"n": name(k), "start": start.isoformat(), "days": DAYS, "lines": []}
            for line in sorted(lines, key=line_key):
                dirs = []
                for label in sorted(set(lines[line])):
                    v = deps[(k, line, label)]
                    variants, dmap = [], ""
                    for active_now in on:
                        mins = sorted(set(m for s, m in v if s in active_now))
                        enc = "".join(A[m // 64] + A[m % 64] for m in mins)
                        if enc not in variants:
                            variants.append(enc)
                        dmap += A[variants.index(enc)]
                    if max(len(x) // 2 for x in variants) < min_trips:   # runs to and from the depot
                        continue
                    kind = label if label in ("in", "out") else ("a" if label == "d0" else "b")
                    end = pos[ends[(k, line, label)].most_common(1)[0][0]]
                    # The route of the most common trip: each stop with its arrival in minutes from the departure here; "i" is this stop.
                    (pid, at, dep0), _ = routes_at[(k, line, label)].most_common(1)[0]
                    route = [[name(st_), arr - dep0] for st_, arr in patterns[pid]]
                    route[at][1] = 0
                    dirs.append({"k": kind, "c": compass(pos[k], end), "h": heads[(k, line, label)].most_common(1)[0][0], "p": variants, "d": dmap, "r": route, "i": at})
                if dirs:
                    entry["lines"].append({"l": line, "dirs": dirs})
            if not entry["lines"]:
                continue
            sid = k.replace("/", "_")
            json.dump(entry, open(os.path.join(out, folder, sid + ".json"), "w"), ensure_ascii=False, separators=(",", ":"))
            index.append({"id": sid, "n": name(k), "a": round(pos[k][0], 5), "o": round(pos[k][1], 5), "l": [x["l"] for x in entry["lines"]]})
        json.dump(index, open(os.path.join(out, index_file), "w"), ensure_ascii=False, separators=(",", ":"))
        print(folder, len(index), "stops written, from", start)
    open(os.path.join(out, ".nojekyll"), "w").close()

if __name__ == "__main__":
    main()
