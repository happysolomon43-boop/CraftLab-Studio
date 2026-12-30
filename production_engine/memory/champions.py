"""Champions, trials and picks on the studio memory ledger.

``champion/<medium>/<show>/<dept>`` holds owner-signed ``champion.set`` decisions only; the first
is the ``baseline`` that freezes the ``v0`` variety reel. Anything can be appended to a ledger, so
the signature chain is verified on every read, and a promotion is recomputed from the raw picks,
locks and reels rather than read from a stored verdict.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from production_engine.memory import ed25519, variety
from production_engine.memory import governance as G
from production_engine.memory import trials as T
from production_engine.memory.ledger import Ledger
from studio_core.io import (GateFailureError, SchemaError, canonical_json_bytes, canonical_sha256,
                            parse_json_strict, studio_root)
from studio_registry import params as P

OWNER = "owner"


class ChampionError(GateFailureError):
    default_code = "ERR_UNSIGNED_CHAMPION"


@dataclass(frozen=True)
class Champion:
    event: str
    release_sha: str | None          # None: the v0 engine defaults
    release: dict[str, Any] | None
    v0_sha: str                      # frozen reel, never changes after the baseline
    reel_sha: str                    # reel of the champion itself


def stream(kind: str, scope: Mapping[str, str]) -> str:
    return f"{kind}/{scope['medium']}/{scope['show']}/{scope['department']}"


def put_json(ledger: Ledger, value: Any) -> str:
    return ledger.put_blob(canonical_json_bytes(value))


def get_json(ledger: Ledger, digest: str) -> Any:
    return parse_json_strict(ledger.blob(digest), label=f"blob {digest[:12]}")


def _check_scope(scope: Mapping[str, str]) -> dict[str, str]:
    if set(scope) != {"medium", "show", "department", "engine"} or scope["department"] not in P.DEPARTMENTS \
            or not all(isinstance(v, str) and v and "/" not in v and not v.startswith(".") for v in scope.values()):
        raise SchemaError("a scope is medium, show, department and engine, each a plain name")
    return dict(scope)


# ---- the owner key ---------------------------------------------------------------------------
def keygen(key_path: Path | str, *, lock_path: Path | str | None = None) -> str:
    """Create the owner's private seed outside the repository and enrol its public key."""
    lock_path = Path(lock_path or G.LOCK_PATH)
    lock = G.verify_lock(lock_path)
    if lock["owner_public_key"]:
        raise ChampionError("an owner is already enrolled; changing it is a reviewed edit of governance.lock",
                            code="ERR_OWNER_ENROLLED")
    path = Path(key_path).expanduser().resolve()
    if path.is_relative_to(studio_root().resolve()):
        raise ChampionError("keep the owner key outside the repository", code="ERR_KEY_LOCATION")
    seed = secrets.token_bytes(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w") as out:
        out.write(seed.hex() + "\n")
    public = ed25519.public_key(seed).hex()
    G.write_lock(lock_path, owner_public_key=public)
    return public


def load_key(key_path: Path | str) -> bytes:
    try:
        seed = bytes.fromhex(Path(key_path).expanduser().read_text().strip())
    except (OSError, ValueError) as exc:
        raise ChampionError(f"cannot read the owner key: {exc}", code="ERR_NOT_OWNER") from exc
    if len(seed) != 32:
        raise ChampionError("the owner key is not a 32-byte seed", code="ERR_NOT_OWNER")
    return seed


class Office:
    """Everything that reads or writes champions, bound to one ledger and one governance lock."""

    def __init__(self, ledger: Ledger, *, lock_path: Path | str | None = None):
        self.ledger = ledger
        self.lock_path = lock_path

    def _public(self) -> bytes:
        key = G.verify_lock(self.lock_path)["owner_public_key"]
        if not key:
            raise ChampionError("no owner is enrolled in governance.lock", code="ERR_OWNER_UNENROLLED")
        return bytes.fromhex(key)

    # ---- champion chain ------------------------------------------------------------------------
    @staticmethod
    def _message(name: str, actor: str, payload: Mapping[str, Any], parents: Sequence[str]) -> bytes:
        body = {k: v for k, v in payload.items() if k != "owner_signature"}
        return canonical_json_bytes({"stream": name, "actor": actor, "payload": body, "parents": sorted(parents)})

    def _history(self, name: str) -> dict[str, dict[str, Any]]:
        """Every champion event reachable from the heads, each one verified."""
        public = self._public()
        events = self.ledger.events(name)
        todo, seen = self.ledger.heads(name), {}
        while todo:
            ident = todo.pop()
            if ident in seen:
                continue
            event = seen[ident] = events[ident]
            payload = event["payload"]
            try:
                signature = bytes.fromhex(payload.get("owner_signature", ""))
            except (TypeError, ValueError):
                signature = b""
            if event["actor"] != OWNER or payload.get("type") != "champion.set" or not ed25519.verify(
                    public, self._message(name, event["actor"], payload, event["parents"]), signature):
                raise ChampionError(f"{name}: event {ident[:12]} is not an owner-signed champion.set")
            todo += event["parents"]
        if seen:
            roots = [e for e in seen.values() if not e["parents"]]
            if len(roots) != 1 or roots[0]["payload"]["action"] != "baseline" \
                    or len({e["payload"]["v0"] for e in seen.values()}) != 1:
                raise ChampionError(f"{name}: history does not start at one v0 baseline")
        return seen

    def was_champion(self, scope: Mapping[str, str], release_sha: str) -> bool:
        """True if the owner ever signed this release for this scope (a later rollback keeps it valid)."""
        scope = _check_scope(scope)
        return any(event["payload"]["release"] == release_sha
                   for event in self._history(stream("champion", scope)).values())

    def champion(self, scope: Mapping[str, str]) -> Champion | None:
        name = stream("champion", scope)
        head = self.ledger.current(name)                     # two heads raise ERR_FORK
        if head is None:
            return None
        self._history(name)
        payload = head[1]["payload"]
        sha = payload["release"]
        release = None if sha is None else P.validate_release(get_json(self.ledger, sha))
        return Champion(head[0], sha, release, payload["v0"], payload["reel"])

    def _sign_and_append(self, name: str, seed: bytes, payload: dict[str, Any], parents: list[str]) -> str:
        if ed25519.public_key(seed) != self._public():
            raise ChampionError("this key is not the enrolled owner's", code="ERR_NOT_OWNER")
        payload["owner_signature"] = ed25519.sign(seed, self._message(name, OWNER, payload, parents)).hex()
        return self.ledger.append(name, payload, actor=OWNER, parents=parents)

    def baseline(self, scope: Mapping[str, str], seed: bytes, v0_reel: Mapping[str, Any]) -> str:
        scope = _check_scope(scope)
        name = stream("champion", scope)
        if self.ledger.heads(name):
            raise ChampionError(f"{name} already has a baseline; v0 is frozen", code="ERR_V0_FROZEN")
        variety.check(v0_reel, v0_reel)                      # refuses a reel too small or too flat to guard
        digest = put_json(self.ledger, v0_reel)
        return self._sign_and_append(name, seed, {"type": "champion.set", "action": "baseline", "release": None,
                                                  "v0": digest, "reel": digest}, [])

    def rollback(self, scope: Mapping[str, str], seed: bytes, release_sha: str | None) -> str:
        """Back to any earlier champion (``None`` is v0). Also the way out of a forked register."""
        name = stream("champion", _check_scope(scope))
        history = self._history(name)
        earlier = [e["payload"] for e in history.values() if e["payload"]["release"] == release_sha]
        if not earlier:
            raise ChampionError("that release was never champion here", code="ERR_UNKNOWN_RELEASE")
        return self._sign_and_append(name, seed, {
            "type": "champion.set", "action": "rollback", "release": release_sha,
            "v0": earlier[0]["v0"], "reel": earlier[0]["reel"]}, self.ledger.heads(name))

    # ---- trials --------------------------------------------------------------------------------
    def _other_reels(self, scope: Mapping[str, str]) -> dict[str, tuple[Any, Any]]:
        """Current champions of the same department in every other medium/show."""
        mine = stream("champion", scope)
        names = {e["stream"] for e in self.ledger.events().values()
                 if e["stream"].startswith("champion/") and e["stream"].endswith("/" + scope["department"])}
        out = {}
        for name in sorted(names - {mine}):
            _, medium, show, department = name.split("/")
            other = self.champion({"medium": medium, "show": show, "department": department, "engine": "-"})
            if other is not None:
                out[name] = (get_json(self.ledger, other.v0_sha), get_json(self.ledger, other.reel_sha))
        return out

    def _variety(self, scope: Mapping[str, str], champion: Champion, reel: Mapping[str, Any]) -> dict[str, Any]:
        return variety.check(get_json(self.ledger, champion.v0_sha), reel, others=self._other_reels(scope))

    def current_trial(self, scope: Mapping[str, str]) -> tuple[str, dict[str, Any]] | None:
        head = self.ledger.current(stream("trial", scope))
        if head is None or head[1]["payload"]["type"] != "trial.open":
            return None
        return head[0], head[1]["payload"]["trial"]

    def propose(self, scope: Mapping[str, str], change: Mapping[str, Any], *,
                exposure_ev: float = 0.0) -> dict[str, Any]:
        """The challenger release: the champion plus exactly one parameter."""
        scope = _check_scope(scope)
        champion = self.champion(scope)
        if champion is None:
            raise ChampionError(f"{stream('champion', scope)} has no owner-signed v0 baseline",
                                code="ERR_NO_BASELINE")
        if len(change) != 1 or "compensation.exposure_ev" in change:
            raise ChampionError("a challenger changes exactly one parameter", code="ERR_MULTI_VARIABLE")
        base: dict[str, Any] = {}
        if champion.release is not None:
            if champion.release["scope"] != scope:
                raise ChampionError("the champion was proven for another engine", code="ERR_SCOPE_CONTAMINATION")
            base = dict(champion.release["params"])
        (name, value), = change.items()
        if base.get(name, P.parameter(name).default) == value:
            raise ChampionError(f"{name} is already {value}", code="ERR_NO_EFFECT")
        params = {**base, name: value}
        ev = round(base.get("compensation.exposure_ev", 0.0) + exposure_ev, 4)
        if ev or "compensation.exposure_ev" in base:
            params["compensation.exposure_ev"] = ev
        release = {"schema": P.RELEASE_SCHEMA, "scope": scope, "params": params, "parent": champion.release_sha,
                   "release_id": f"{scope['department']}-"
                                 f"{canonical_sha256([scope, params, champion.release_sha])[:12]}"}
        return P.validate_release(release)

    def open_trial(self, scope: Mapping[str, str], change: Mapping[str, Any], *,
                   units: Sequence[Mapping[str, Any]], catches: Sequence[Mapping[str, str]],
                   reel: Mapping[str, Any], exposure_ev: float = 0.0, seed: str | None = None) -> str:
        """Lock the units, then freeze the sheet. Any lock or variety miss rejects for good."""
        G.verify_lock(self.lock_path)
        release = self.propose(scope, change, exposure_ev=exposure_ev)
        champion = self.champion(scope)
        department = scope["department"]
        name = stream("trial", scope)
        running = self.current_trial(scope)
        if running and self.evaluate(scope)["decision"] != "reject":
            raise ChampionError("this scope already has an open trial", code="ERR_TRIAL_OPEN")
        sha = put_json(self.ledger, release)
        for event in self.ledger.events(name).values():
            payload = event["payload"]
            tried = payload.get("trial") if payload["type"] == "trial.open" else payload
            if isinstance(tried, dict) and tried.get("release") == sha:
                raise ChampionError("this challenger was already tried against this champion",
                                    code="ERR_TRIAL_REPEAT")
        T.check_units(units, department)
        v0 = get_json(self.ledger, champion.v0_sha)
        if {u["setup_sha256"] for u in units} & set(v0):
            raise SchemaError("variety reel setups must be separate from the duel kit")
        failed = {u["id"]: f for u in units if (f := T.unit_lock_failures(u, department))}
        report = self._variety(scope, champion, reel)
        if failed or not report["ok"]:
            reasons = {"unit_locks": failed, "variety": report["failures"]}
            self.ledger.append(name, {"type": "trial.rejected", "release": sha, "reasons": reasons}, actor="rsi")
            raise ChampionError("challenger rejected before any picking",
                                code="ERR_UNIT_LOCK" if failed else "ERR_VARIETY", details=reasons)
        seed = seed or secrets.token_hex(16)
        T.build_sheet(seed, units, catches)                  # fail now if there are too few catches
        return self.ledger.append(name, {"type": "trial.open", "trial": {
            "scope": dict(scope), "champion_event": champion.event, "release": sha, "seed": seed,
            "units": [dict(u) for u in units], "catches": [dict(c) for c in catches],
            "reel": put_json(self.ledger, reel)}}, actor="rsi")

    def _open_or_raise(self, scope: Mapping[str, str]) -> tuple[str, dict[str, Any]]:
        found = self.current_trial(scope)
        if found is None:
            raise ChampionError("there is no open trial in this scope", code="ERR_NO_TRIAL")
        return found

    def sheet(self, scope: Mapping[str, str]) -> dict[str, Any]:
        ident, trial = self._open_or_raise(scope)
        key = T.build_sheet(trial["seed"], trial["units"], trial["catches"])
        return {"trial": ident, "items": T.public_sheet(key)}

    def pick(self, scope: Mapping[str, str], item: str, choice: str, *, session: str,
             actor: str = OWNER) -> str:
        ident, trial = self._open_or_raise(scope)
        items = {i["item"] for i in T.build_sheet(trial["seed"], trial["units"], trial["catches"])}
        if item not in items or choice not in T.CHOICES or not session:
            raise SchemaError(f"pick an item of this sheet with a, b or none, inside a named session: {item!r}")
        return self.ledger.append("picks", {"type": "pick", "trial": ident, "session": session, "item": item,
                                            "choice": choice}, actor=actor)

    def evaluate(self, scope: Mapping[str, str]) -> dict[str, Any]:
        ident, trial = self._open_or_raise(scope)
        key = T.build_sheet(trial["seed"], trial["units"], trial["catches"])
        picks = [e["payload"] for e in self.ledger.events("picks").values()
                 if e["payload"].get("trial") == ident and e["actor"] == OWNER]
        return {"trial": ident, **T.evaluate(key, picks)}

    def promote(self, scope: Mapping[str, str], seed: bytes, *, continuity: Mapping[str, Any]) -> str:
        """Owner sign-off. Every condition is recomputed here."""
        result = self.evaluate(scope)
        ident, trial = self._open_or_raise(scope)
        if result["decision"] != "promote":
            raise ChampionError(f"the trial has not passed: {result['decision']} at e={result['e']:.3g}",
                                code="ERR_NOT_PROVEN", details=result)
        frozen = continuity.get("look_frozen") is True
        sheet = isinstance(continuity.get("sheet_sha256"), str) and len(continuity["sheet_sha256"]) == 64 \
            and len(set(continuity.get("episodes") or ())) >= 2
        if not (frozen or sheet):
            raise ChampionError("promotion needs a two-episode continuity sheet or a look_frozen lock",
                                code="ERR_CONTINUITY")
        champion = self.champion(scope)
        if champion is None or champion.event != trial["champion_event"]:
            raise ChampionError("the champion changed since this trial opened", code="ERR_STALE_TRIAL")
        release = P.validate_release(get_json(self.ledger, trial["release"]))
        T.check_units(trial["units"], scope["department"])
        reel = get_json(self.ledger, trial["reel"])
        failed = {u["id"]: f for u in trial["units"] if (f := T.unit_lock_failures(u, scope["department"]))}
        if failed or release["parent"] != champion.release_sha or not self._variety(scope, champion, reel)["ok"]:
            raise ChampionError("the trial no longer satisfies its locks", code="ERR_UNIT_LOCK")
        name = stream("champion", scope)
        event = self._sign_and_append(name, seed, {
            "type": "champion.set", "action": "promote", "release": trial["release"], "v0": champion.v0_sha,
            "reel": trial["reel"], "trial": ident, "continuity": dict(continuity),
            "e": result["e"], "n": result["n"]}, [champion.event])
        self.ledger.append(stream("trial", scope), {"type": "trial.closed", "trial": ident, "outcome": "promoted"},
                           actor="rsi")
        return event
