"""MRT network and door-to-door commute estimate (Dijkstra).

This is the fallback and bulk estimator. Real routes come from OneMap; this module
is used when OneMap is down or rate-limited, to pre-filter every listing cheaply
before calling OneMap for the shortlist, and to run without any account (replay /
evaluation). The network is a graph, so any destination works.

Time model:
    walk in  = straight-line metres x 1.25 / 80 m per min  (min 1)
    wait     = 3 min, ride = 2 min per stop, transfer = 5 min per line change
    walk out = 3 min if the station is under the destination (<=150 m),
               otherwise walk minutes + 1
    boarding stations: every station within 3 km of home; walking the whole way
    wins if the destination is within 1.3 km and that is quicker.
"""
from __future__ import annotations

import heapq
import json
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache

from rental_agent.config import GEO_DIR

WAIT_MIN, RIDE_MIN, TRANSFER_MIN = 3, 2, 5
MAX_ACCESS_M, MAX_EGRESS_M, DIRECT_WALK_M, UNDER_STATION_M = 3000, 2000, 1300, 150
LINE_NAME = {"EW": "东西线", "NS": "南北线", "NE": "东北线", "CC": "环线", "DT": "滨海市区线",
             "TE": "汤申-东海岸线", "CG": "东西线机场支线"}
LINE_NAME_EN = {"EW": "East-West Line", "NS": "North-South Line", "NE": "North East Line", "CC": "Circle Line",
                "DT": "Downtown Line", "TE": "Thomson-East Coast Line", "CG": "East-West Line (Changi Airport branch)"}


def to_rad(x: float) -> float:
    return x * math.pi / 180          # same operation order as the JS version


def dist_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    d_lat, d_lng = to_rad(lat2 - lat1), to_rad(lng2 - lng1)
    h = math.sin(d_lat / 2) ** 2 + math.cos(to_rad(lat1)) * math.cos(to_rad(lat2)) * math.sin(d_lng / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def js_round(x: float) -> int:
    return math.floor(x + 0.5)


def walk_min(metres: float) -> int:
    return max(1, js_round(metres * 1.25 / 80))


@dataclass(frozen=True)
class Station:
    code: str
    name: str
    lat: float
    lng: float

    @property
    def line(self) -> str:
        return re.match(r"[A-Z]+", self.code).group()

    @property
    def number(self) -> int:
        return int(self.code[len(self.line):])


@dataclass
class Leg:
    line: str
    codes: list[str]

    @property
    def stops(self) -> int:
        return len(self.codes) - 1


@dataclass
class Route:
    minutes: int
    method: str = "dijkstra"
    start: Station | None = None
    access_m: float = 0.0
    legs: list[Leg] = field(default_factory=list)
    end: Station | None = None
    egress_m: float = 0.0
    steps: list[str] = field(default_factory=list)          # in Chinese
    steps_en: list[str] = field(default_factory=list)       # the same steps in English

    @property
    def transfers(self) -> int:
        return max(0, len(self.legs) - 1)

    @property
    def summary(self) -> str:
        if not self.start:
            return "步行"
        return f"{self.start.code} {self.start.name} {js_round(self.access_m / 10) * 10}m"


_BOX_LAT = MAX_ACCESS_M / 111_000 * 1.02            # degrees of latitude in 3 km, with a margin
_BOX_LNG = _BOX_LAT / math.cos(math.radians(1.5))     # Singapore sits at about 1.3° N


@dataclass
class DestTable:
    cost: dict          # (station, line or None) -> minutes to the destination from that state
    nxt: dict           # (station, line or None) -> next state, None = alight and walk
    egress: dict        # station -> metres to the destination
    dest_lat: float
    dest_lng: float


class TransitGraph:
    def __init__(self, stations: list[Station]):
        self.st = {s.code: s for s in stations}
        self.adj: dict[str, list[tuple[str, str]]] = {c: [] for c in self.st}   # code -> [(neighbour, line)]
        self.siblings: dict[str, list[str]] = {c: [] for c in self.st}          # same physical interchange
        self._build()
        self._boarding = [s for s in self.st.values() if not s.code.startswith("CE")]
        self.xy = {c: [s.lat, s.lng] for c, s in self.st.items()}

    # Lines run in station-number order; missing numbers (NE2, NS6, CC18, TE21) are skipped.
    def _chain(self, codes: list[str], line: str) -> None:
        codes = [c for c in codes if c in self.st]
        for a, b in zip(codes, codes[1:]):
            self.adj[a].append((b, line))
            self.adj[b].append((a, line))

    def _build(self) -> None:
        by_line: dict[str, list[Station]] = {}
        for s in self.st.values():
            by_line.setdefault(s.line, []).append(s)
        for line in ("EW", "NS", "NE", "CC", "DT", "TE"):
            self._chain([s.code for s in sorted(by_line.get(line, []), key=lambda s: s.number)], line)
        self._chain(["EW4", "CG1", "CG2"], "CG")                     # airport branch from Tanah Merah
        self._chain(["CC32", "CE2", "CE1", "CC4"], "CC")             # Circle Line stage 6 closes the loop
        by_name: dict[str, list[str]] = {}
        for s in self.st.values():
            by_name.setdefault(s.name, []).append(s.code)
        for codes in by_name.values():
            for c in codes:
                self.siblings[c] = [o for o in codes if o != c]

    def nearest(self, lat: float, lng: float) -> tuple[Station, float]:
        best = min((s for s in self.st.values() if not s.code.startswith("CE")),
                   key=lambda s: dist_m(lat, lng, s.lat, s.lng))
        return best, dist_m(lat, lng, best.lat, best.lng)

    def route(self, lat: float, lng: float, dest_lat: float, dest_lng: float, dest_name: str = "目的地") -> Route | None:
        """Fastest door-to-door estimate; None if no station within 3 km and too far to walk."""
        starts = [(walk_min(d) + WAIT_MIN, s.code, d) for s in self.st.values()
                  if not s.code.startswith("CE") and (d := dist_m(lat, lng, s.lat, s.lng)) <= MAX_ACCESS_M]
        best: Route | None = None
        if starts:
            best = self._dijkstra(starts, dest_lat, dest_lng, dest_name)
        d_direct = dist_m(lat, lng, dest_lat, dest_lng)
        if d_direct <= DIRECT_WALK_M and (best is None or walk_min(d_direct) <= best.minutes):
            best = Route(minutes=walk_min(d_direct), method="walk",
                         steps=[f"步行约 {walk_min(d_direct)} 分钟到{dest_name}"],
                         steps_en=[f"Walk about {walk_min(d_direct)} min to {dest_name}"])
        return best

    def _dijkstra(self, starts, dest_lat, dest_lng, dest_name) -> Route | None:
        # State = (station code, line currently riding or None). A line change costs a transfer.
        dist: dict[tuple[str, str | None], int] = {}
        prev: dict[tuple[str, str | None], tuple | None] = {}
        access: dict[str, float] = {}
        heap = []
        seq = 0                                       # tie-breaker so heap never compares parents
        for cost, code, d in starts:
            heapq.heappush(heap, (cost, code, "", seq, None))
            seq += 1
            access[code] = d
        while heap:
            cost, code, line, _, parent = heapq.heappop(heap)
            key = (code, line or None)
            if key in dist:
                continue
            dist[key], prev[key] = cost, parent
            # Changing platforms inside an interchange is only free mid-journey (the line change is
            # charged as a transfer when the next ride starts). Before boarding, the walk-in must go
            # to the platform actually used, otherwise a closer entrance of another line would be free.
            for sib in (self.siblings[code] if line else []):
                if (sib, line or None) not in dist:
                    seq += 1
                    heapq.heappush(heap, (cost, sib, line, seq, key))
            for nbr, ln in self.adj[code]:
                add = RIDE_MIN + (TRANSFER_MIN if line and line != ln else 0)
                if (nbr, ln) not in dist:
                    seq += 1
                    heapq.heappush(heap, (cost + add, nbr, ln, seq, key))
        best_key, best_total, best_egress = None, None, 0.0
        for key in sorted(dist, key=lambda k: (dist[k], k[0], k[1] or "")):
            s = self.st[key[0]]
            e = dist_m(s.lat, s.lng, dest_lat, dest_lng)
            if e > MAX_EGRESS_M or key[1] is None:                 # must actually ride
                continue
            total = dist[key] + (3 if e <= UNDER_STATION_M else walk_min(e) + 1)
            if best_total is None or total < best_total:
                best_key, best_total, best_egress = key, total, e
        if best_key is None:
            return None
        # Rebuild legs from the predecessor chain.
        chain = []
        k = best_key
        while k is not None:
            chain.append(k)
            k = prev[k]
        chain.reverse()
        return self._route_from_chain(chain, best_total, access.get(chain[0][0], 0.0), best_egress, dest_name)

    def _route_from_chain(self, chain: list[tuple], minutes: int, access_m: float, egress_m: float,
                          dest_name: str) -> Route:
        start = self.st[chain[0][0]]
        legs: list[Leg] = []
        for code, line in chain:
            if line is None:
                continue
            if legs and legs[-1].line == line and code != legs[-1].codes[-1]:
                if self.st[code].name == self.st[legs[-1].codes[-1]].name:
                    continue
                legs[-1].codes.append(code)
            elif not legs or legs[-1].line != line:
                # first code of the leg is where we boarded (the previous state's station)
                idx = chain.index((code, line))
                board = chain[idx - 1][0] if idx > 0 else code
                legs.append(Leg(line=line, codes=[board, code]))
        route = Route(minutes=minutes, start=start, access_m=access_m, legs=legs,
                      end=self.st[chain[-1][0]], egress_m=egress_m)
        route.steps = self._steps(route, dest_name)
        route.steps_en = self._steps_en(route, dest_name)
        return route

    # ------------------------------------------------------------ many homes, one destination
    def access(self, lat: float, lng: float) -> tuple[list[tuple[str, float, int]], tuple[Station, float]]:
        """Stations within walking range of a home (code, metres, walk + wait minutes), and the nearest.

        Depends only on the home, so callers can cache it. A box test skips the far stations
        before the exact distance (same formula and rounding as route())."""
        near, best = [], None
        for s in self._boarding:
            if abs(s.lat - lat) > _BOX_LAT or abs(s.lng - lng) > _BOX_LNG:
                continue
            d = dist_m(lat, lng, s.lat, s.lng)
            if d <= MAX_ACCESS_M:
                near.append((s.code, d, walk_min(d) + WAIT_MIN))
                if best is None or d < best[1]:
                    best = (s, d)
        return near, best or self.nearest(lat, lng)

    def to_destination(self, dest_lat: float, dest_lng: float) -> "DestTable":
        """One reverse Dijkstra over (station, line) states: the fastest time from every state to the
        destination, with the next state to take. route_from() then costs a few lookups per home
        and gives the same minutes as route(). Among equally fast routes it may pick another one."""
        lines = sorted({ln for nbrs in self.adj.values() for _, ln in nbrs})
        cost: dict[tuple, int] = {}
        nxt: dict[tuple, tuple | None] = {}
        egress: dict[str, float] = {}
        heap, seq = [], 0
        for code, s in self.st.items():
            e = dist_m(s.lat, s.lng, dest_lat, dest_lng)
            egress[code] = e
            if e <= MAX_EGRESS_M:                          # alight here (only while riding a line)
                for ln in lines:
                    heapq.heappush(heap, (3 if e <= UNDER_STATION_M else walk_min(e) + 1, seq, code, ln, None))
                    seq += 1
        while heap:
            c, _, code, line, after = heapq.heappop(heap)       # seq before the state: None never compared
            key = (code, line)
            if key in cost:
                continue
            cost[key], nxt[key] = c, after
            if line is None:
                continue
            for sib in self.siblings[code]:                # (sib, line) -> (code, line) is free mid-journey
                if (sib, line) not in cost:
                    seq += 1
                    heapq.heappush(heap, (c, seq, sib, line, key))
            for prev_code, ln in self.adj[code]:          # (prev_code, any state) rides line `line` to here
                if ln != line:
                    continue
                for pl in (*lines, None):
                    if (prev_code, pl) in cost:
                        continue
                    seq += 1
                    heapq.heappush(heap, (c + RIDE_MIN + (TRANSFER_MIN if pl and pl != line else 0),
                                          seq, prev_code, pl, key))
        return DestTable(cost, nxt, egress, dest_lat, dest_lng)

    def route_from(self, lat: float, lng: float, table: "DestTable", dest_name: str = "目的地",
                   near: list[tuple[str, float]] | None = None) -> Route | None:
        """route() for one home, using a destination table (and, optionally, cached access stations)."""
        if near is None:
            near = self.access(lat, lng)[0]
        best = None
        for code, d, *pre in near:                     # (code, metres[, walk + wait minutes])
            c = table.cost.get((code, None))
            if c is None:
                continue
            total = (pre[0] if pre else walk_min(d) + WAIT_MIN) + c
            if best is None or total < best[0]:
                best = (total, code, d)
        route = None
        if best is not None:
            chain, k = [], (best[1], None)
            while k is not None:
                chain.append(k)
                k = table.nxt[k]
            route = self._route_from_chain(chain, best[0], best[2], table.egress[chain[-1][0]], dest_name)
        d_direct = dist_m(lat, lng, table.dest_lat, table.dest_lng)
        if d_direct <= DIRECT_WALK_M and (route is None or walk_min(d_direct) <= route.minutes):
            route = Route(minutes=walk_min(d_direct), method="walk",
                          steps=[f"步行约 {walk_min(d_direct)} 分钟到{dest_name}"],
                          steps_en=[f"Walk about {walk_min(d_direct)} min to {dest_name}"])
        return route

    def _steps(self, r: Route, dest_name: str) -> list[str]:
        steps = [f"步行约 {walk_min(r.access_m)} 分钟到 {r.start.name} 站（{r.start.code}）"]
        for i, leg in enumerate(r.legs):
            if i > 0:
                steps.append(f"在 {self.st[leg.codes[0]].name} 站换乘")
            steps.append(f"坐{LINE_NAME.get(leg.line, leg.line)} {leg.stops} 站到 {self.st[leg.codes[-1]].name} 站")
        if r.egress_m > UNDER_STATION_M:
            steps.append(f"出站步行约 {walk_min(r.egress_m)} 分钟到{dest_name}")
        return steps

    def _steps_en(self, r: Route, dest_name: str) -> list[str]:
        steps = [f"Walk about {walk_min(r.access_m)} min to {r.start.name} station ({r.start.code})"]
        for i, leg in enumerate(r.legs):
            if i > 0:
                steps.append(f"Change at {self.st[leg.codes[0]].name} station")
            stops = f"{leg.stops} stop" + ("" if leg.stops == 1 else "s")
            steps.append(f"Take the {LINE_NAME_EN.get(leg.line, leg.line)} {stops} to {self.st[leg.codes[-1]].name} station")
        if r.egress_m > UNDER_STATION_M:
            steps.append(f"Exit and walk about {walk_min(r.egress_m)} min to {dest_name}")
        return steps


@lru_cache(maxsize=1)
def load_graph() -> TransitGraph:
    items = json.loads((GEO_DIR / "stations.json").read_text(encoding="utf-8"))["items"]
    return TransitGraph([Station(**s) for s in items])
