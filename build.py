"""Builds tram departure files for every Brno tram stop from the IDS JMK GTFS feed.

Output (docs/, served by GitHub Pages):
  stops.json          [{id, n (name), a (lat), o (lon), l (lines)}]
  s/<id>.json         {n, start, days, lines: [{l, dirs: [{k: "in"|"out"|"a"|"b", h (headsign), p: [variants], d: day map}]}]}
A variant is the minutes of the departures of one day, 2 chars each in base 64 (minute of the service day, may be >= 1440).
d holds 1 char per day from start: the index of that day's variant, base 64.
k: "in" still reaches the centre (stops within 700 m of náměstí Svobody), "out" does not; at stops in the centre "a" and "b" are the 2 directions by headsign.

Usage: python build.py [path to gtfs.zip or folder]   (default: downloads the feed)
"""
import csv, collections, datetime, io, json, math, os, shutil, sys, urllib.request, zipfile

FEED = "https://kordis-jmk.cz/gtfs/gtfs.zip"
CENTRE = (49.19475, 16.60837)   # náměstí Svobody
CENTRE_RADIUS = 700             # metres: stops this close count as in the centre (Hlavní nádraží, Česká, Malinovského náměstí)
DAYS = 150                      # days ahead to publish
A = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

def dist(a, b):
    dy = (a[0] - b[0]) * 111320
    dx = (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)

def open_feed(src):
    if src and os.path.isdir(src):
        return lambda f: open(os.path.join(src, f), encoding="utf-8-sig")
    data = open(src, "rb").read() if src else urllib.request.urlopen(FEED, timeout=120).read()
    z = zipfile.ZipFile(io.BytesIO(data))
    return lambda f: io.TextIOWrapper(z.open(f), encoding="utf-8-sig")

def main():
    op = open_feed(sys.argv[1] if len(sys.argv) > 1 else None)
    rd = lambda f: csv.DictReader(op(f))
    routes = {r["route_id"]: r for r in rd("routes.txt") if r["route_type"] == "0"}
    trips = {t["trip_id"]: t for t in rd("trips.txt") if t["route_id"] in routes}
    stops = {s["stop_id"]: s for s in rd("stops.txt")}
    station = lambda sid: stops[sid]["parent_station"] or sid
    seqs = collections.defaultdict(list)
    for st in rd("stop_times.txt"):
        if st["trip_id"] in trips:
            h, m, _ = map(int, st["departure_time"].split(":"))
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], h * 60 + m, st["pickup_type"]))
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

    # Stations used by trams, with the mean place of their tram platforms.
    places = collections.defaultdict(list)
    for l in seqs.values():
        for _, sid, _, _ in l:
            places[station(sid)].append((float(stops[sid]["stop_lat"]), float(stops[sid]["stop_lon"])))
    pos = {k: (sum(p[0] for p in v) / len(v), sum(p[1] for p in v) / len(v)) for k, v in places.items()}
    name = lambda k: stops[k]["stop_name"]
    central = lambda k: dist(pos[k], CENTRE) < CENTRE_RADIUS

    # Each departure: station, line, direction id, label toward the centre, headsign, service, minute.
    deps = collections.defaultdict(list)   # (station, line, label) -> [(service, minute)]
    heads = collections.defaultdict(collections.Counter)
    for tid, l in seqs.items():
        l.sort()
        t = trips[tid]
        line = routes[t["route_id"]]["route_short_name"]
        for i in range(len(l) - 1):
            _, sid, dep, pickup = l[i]
            if pickup == "1":
                continue
            here = station(sid)
            if central(here):
                label = "d" + t["direction_id"]
            else:   # toward the centre when the trip still reaches a stop in it
                label = "in" if any(central(station(x[1])) for x in l[i + 1:]) else "out"
            deps[(here, line, label)].append((t["service_id"], dep))
            heads[(here, line, label)][t["trip_headsign"]] += 1

    start = datetime.date.today()
    days = [start + datetime.timedelta(n) for n in range(DAYS)]
    services = {s for v in deps.values() for s, _ in v}
    on = [{s for s in services if active(s, d)} for d in days]
    out = "docs"
    shutil.rmtree(os.path.join(out, "s"), ignore_errors=True)
    os.makedirs(os.path.join(out, "s"), exist_ok=True)
    by_station = collections.defaultdict(lambda: collections.defaultdict(list))
    for (k, line, label), v in deps.items():
        by_station[k][line].append(label)
    index = []
    for k, lines in sorted(by_station.items(), key=lambda x: name(x[0])):
        entry = {"n": name(k), "start": start.isoformat(), "days": DAYS, "lines": []}
        for line in sorted((l for l in lines if l.isdigit()), key=int):   # numbered lines only: no historic or special trams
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
                kind = label if label in ("in", "out") else ("a" if label == "d0" else "b")
                dirs.append({"k": kind, "h": heads[(k, line, label)].most_common(1)[0][0], "p": variants, "d": dmap})
            entry["lines"].append({"l": line, "dirs": dirs})
        sid = k.replace("/", "_")
        json.dump(entry, open(os.path.join(out, "s", sid + ".json"), "w"), ensure_ascii=False, separators=(",", ":"))
        index.append({"id": sid, "n": name(k), "a": round(pos[k][0], 5), "o": round(pos[k][1], 5), "l": [x["l"] for x in entry["lines"]]})
    json.dump(index, open(os.path.join(out, "stops.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    open(os.path.join(out, ".nojekyll"), "w").close()
    print(len(index), "stops written, from", start)

if __name__ == "__main__":
    main()
