"""Metric routes through a compiled world, and the timed paths actors follow along them.

Metres, right-handed Z up. Search, clearance and storeys belong to `navmesh`; this
module only times a route and writes the `[t, x, y, yaw, z]` path keys that
`motion_engine.timeline.path_transform` reads. Yaw is in degrees, zero facing +Y.
"""
import math

from fabrication_engine.contracts import number, require

from . import navmesh

TURN_S = 0.2       # time taken to swing round a corner, half before it and half after
_STILL = 1e-6


def route(graph, start_m, goal_m, speed_mps=1.35, actor_capsule=None):
    """A `world-route/v2` that also records the speed it was timed at."""
    result = navmesh.plan_route(graph, start_m, goal_m, speed_mps, actor_capsule)
    result['speed_mps'] = float(speed_mps)
    return result


def _heading(a, b):
    """Yaw facing from a to b, or None for a purely vertical or zero step."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if math.hypot(dx, dy) <= _STILL:
        return None
    return math.degrees(math.atan2(-dx, dy))


def timed_points(route_doc, depart_s=0.0):
    """`[(time, position)]` at every waypoint, with door waiting spent in front of each door."""
    require(route_doc.get('schema') == navmesh.ROUTE_SCHEMA, 'Expected a world-route/v2')
    speed = number(route_doc.get('speed_mps'), 0.05, 15, 'route speed_mps')
    depart = number(depart_s, 0, 1e6, 'depart_s')
    waypoints = route_doc['waypoints']
    require(waypoints, 'Route has no waypoints')
    positions = [tuple(map(float, w['pos_m'])) for w in waypoints]
    # A door may span several waypoints; wait once, at the last waypoint before it.
    stops = [max(i - 1, 0) for i, w in enumerate(waypoints)
             if w['link_kind'] == 'door' and (i == 0 or waypoints[i - 1].get('door_id') != w.get('door_id'))]
    waiting = max(0.0, route_doc['duration_s'] - route_doc['total_length_m'] / speed)
    wait = waiting / len(stops) if stops and waiting > 1e-3 else 0.0
    out, clock = [], depart
    for i, point in enumerate(positions):
        if i:
            clock += math.dist(positions[i - 1], point) / speed
        out.append((clock, point))
        holds = stops.count(i)
        if holds and wait:
            clock += wait * holds
            out.append((clock, point))
    return out


def path_keys(route_doc, depart_s=0.0):
    """Path keys that follow the route exactly and turn smoothly at its corners."""
    timed = timed_points(route_doc, depart_s)
    headings = [_heading(a[1], b[1]) for a, b in zip(timed, timed[1:])]
    # Standing still or climbing straight up keeps facing the way the actor will walk next.
    known = next((h for h in headings if h is not None), 0.0)
    for i, heading in enumerate(headings):
        if heading is None:
            heading = next((h for h in headings[i:] if h is not None), known)
        heading += 360.0 * round((known - heading) / 360.0)      # never spin the long way round
        headings[i] = known = heading
    if not headings:
        headings = [0.0]

    def key(t, p, yaw):
        return [round(t, 6), round(p[0], 4), round(p[1], 4), round(yaw, 3), round(p[2], 4)]

    def between(a, b, t):
        u = (t - a[0]) / (b[0] - a[0])
        return tuple(x + (y - x) * u for x, y in zip(a[1], b[1]))

    keys = [key(timed[0][0], timed[0][1], headings[0])]
    for i in range(1, len(timed) - 1):
        before, here, after = timed[i - 1], timed[i], timed[i + 1]
        old, new = headings[i - 1], headings[i]
        half = min(TURN_S / 2, (here[0] - before[0]) / 2, (after[0] - here[0]) / 2)
        if abs(new - old) <= 0.5 or half <= 1e-4:
            keys.append(key(here[0], here[1], new))
            continue
        # The corner itself stays a key, so turning never cuts across it.
        keys.append(key(here[0] - half, between(before, here, here[0] - half), old))
        keys.append(key(here[0], here[1], (old + new) / 2))
        keys.append(key(here[0] + half, between(here, after, here[0] + half), new))
    if len(timed) > 1:
        keys.append(key(timed[-1][0], timed[-1][1], headings[-1]))
    return keys
