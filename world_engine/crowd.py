"""Staggered departures for several actors walking a compiled world.

Each actor takes its own navmesh route; later actors wait at their start until the
whole timeline, waiting and arrival included, keeps every pair apart. Actors on
different storeys do not conflict. Scheduling only: no camera or culling data.
"""
import math

from fabrication_engine.contracts import identifier, number, require

from . import layout

SCHEMA = 'crowd-schedule/v2'
MAX_ACTORS = 32


def min_separation(a, b, height_m):
    """Closest horizontal approach of two timed paths while their bodies overlap vertically.

    Paths are `[(time, (x, y, z))]`, held at their ends. Exact for piecewise-linear
    motion; infinity when the two are never at the same height.
    """
    times = sorted({t for t, _ in a} | {t for t, _ in b})

    def samples(path):
        out, i = [], 0
        for t in times:
            while i + 1 < len(path) and path[i + 1][0] <= t:
                i += 1
            t0, p0 = path[i]
            if t <= path[0][0]:
                out.append(path[0][1])
            elif i + 1 >= len(path) or t <= t0:
                out.append(p0)
            else:
                t1, p1 = path[i + 1]
                u = (t - t0) / (t1 - t0)
                out.append(tuple(x + (y - x) * u for x, y in zip(p0, p1)))
        return out

    pa, pb = samples(a), samples(b)
    d = [tuple(x - y for x, y in zip(p, q)) for p, q in zip(pa, pb)]
    if len(d) == 1:
        d = d * 2
    best = math.inf
    for start, end in zip(d, d[1:]):
        v = [e - s for s, e in zip(start, end)]
        low, high = 0.0, 1.0
        if abs(v[2]) < 1e-12:
            if abs(start[2]) >= height_m:
                continue
        else:
            u0, u1 = sorted(((-height_m - start[2]) / v[2], (height_m - start[2]) / v[2]))
            low, high = max(low, u0), min(high, u1)
            if low >= high:
                continue
        speed = v[0] * v[0] + v[1] * v[1]
        u = low if speed < 1e-18 else min(high, max(low, -(start[0] * v[0] + start[1] * v[1]) / speed))
        best = min(best, math.hypot(start[0] + v[0] * u, start[1] + v[1] * u))
    return best


def schedule(graph, actors, duration_s, separation_m=None, delay_step_s=0.25):
    """Route every actor in the given order, delaying each until it is clear of those before."""
    duration = number(duration_s, 0.1, 3600, 'duration_s')
    step = number(delay_step_s, 0.05, 5, 'delay_step_s')
    # Two capsule radii is the least that keeps bodies from interpenetrating.
    minimum = 2 * graph.radius
    separation = minimum if separation_m is None else number(separation_m, minimum, 20, 'separation_m')
    require(isinstance(actors, list) and 1 <= len(actors) <= MAX_ACTORS, 'Give 1..%d actors' % MAX_ACTORS)
    placed, rows, seen = [], [], set()
    for actor in actors:
        require(isinstance(actor, dict) and {'actor', 'start_m', 'goal_m'} <= set(actor)
                <= {'actor', 'start_m', 'goal_m', 'speed_mps'}, 'Actors need actor, start_m, goal_m and optionally speed_mps')
        name = identifier(actor['actor'])
        require(name not in seen, 'Duplicate actor ' + name)
        seen.add(name)
        route = layout.route(graph, actor['start_m'], actor['goal_m'], actor.get('speed_mps', 1.35))
        base = layout.timed_points(route)
        travel = base[-1][0]
        require(travel <= duration + 1e-9, f'{name} needs {travel:.2f}s but the shot lasts {duration:.2f}s')
        for attempt in range(int((duration - travel) / step + 1e-9) + 1):
            delay = attempt * step
            # From time zero: waiting at the start is part of the trajectory.
            timed = [(0.0, base[0][1])] + [(t + delay, p) for t, p in base] if delay else base
            if all(min_separation(timed, other, graph.height) >= separation - 1e-6 for other in placed):
                break
        else:
            raise ValueError(f'No safe staggered schedule for {name} within {duration:.2f}s')
        placed.append(timed)
        keys = layout.path_keys(route, delay)
        if delay:
            keys.insert(0, [0.0, *keys[0][1:]])
        rows.append({'actor': name, 'delay_s': round(delay, 6), 'arrive_s': round(delay + travel, 6),
                     'route': route, 'path': keys})
    closest = min((min_separation(a, b, graph.height) for i, a in enumerate(placed) for b in placed[i + 1:]),
                  default=math.inf)
    return {'schema': SCHEMA, 'duration_s': duration, 'separation_m': separation, 'actors': rows,
            'min_separation_m': None if closest == math.inf else round(closest, 4), 'requires_review': True,
            'limits': 'Prioritised departures over static routes; not online replanning or body-mesh collision.'}
