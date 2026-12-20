"""Review ledger for VTOR. Replaying a ledger has no effect on the source catalog."""
from collections import defaultdict
from math import isfinite

from . import vtor
from .split_exports import require, digest

POLICY_VERSION = "vtor-vessel-1"
ENDPOINTS = {
    "TARGET_EVENT": ("observations", "vessel_times"),
    "EVENT_ENCOUNTER": ("vessel_times", "encounters"),
    "ENCOUNTER_VESSEL": ("encounters", "vessels"),
}
SPEC = (
    "decision_id:s! association_id:s! curation_version:s! relation:s! child_type:s! "
    "child_id:s! parent_type:s! parent_id:s! evidence_table:s! evidence_key:s! "
    "status:s! reason:s! method:s! policy_version:s! score:f reviewer:s "
    "decided_utc:s supersedes:s"
)


def decision(relation, child, parent, table, key, reason, *, version="1",
             status="candidate", method="legacy_crosswalk", score=None,
             reviewer=None, decided_utc=None, supersedes=None):
    child_type, parent_type = ENDPOINTS[relation]
    row = dict(association_id=vtor.uid("association", relation, child, parent),
               curation_version=version, relation=relation, child_type=child_type,
               child_id=child, parent_type=parent_type, parent_id=parent,
               evidence_table=table, evidence_key=key, reason=reason, status=status,
               method=method, policy_version=POLICY_VERSION, score=None if score is None else float(score),
               reviewer=reviewer, decided_utc=decided_utc, supersedes=supersedes)
    return dict(decision_id=vtor.uid("decision", row), **row)


def encounter(event):
    return vtor.uid("encounter", event)


def crosswalk(observations, events):
    for o in observations:
        yield decision("TARGET_EVENT", o["observation_id"], o["time_candidate_id"],
                       "observations", o["observation_id"], "existing_time_candidate")
    for e in events:
        key = e["vessel_time_id"]
        yield decision("EVENT_ENCOUNTER", key, encounter(key), "vessel_times", key,
                       "singleton_encounter")
        yield decision("ENCOUNTER_VESSEL", encounter(key), e["vessel_id"],
                       "vessel_times", key, e["status"])


def check_event(rows, take):
    """Check the whole proposed event. Singleton review preserves missing timestamps."""
    require(all(r["data_take_group_id"] == take for r in rows), "Incompatible data-take")
    if len(rows) < 2:
        return
    require(len({r["scene_id"] for r in rows}) == len(rows), "Repeated scene")
    times = [vtor.timestamp(r["sar_datetime_utc"]) for r in rows]
    require(None not in times, "Missing SAR timestamp")
    require((max(times) - min(times)).total_seconds() <= vtor.POLICY["max_temporal_seconds"],
            "Full SAR span exceeds bound")


def replay(rows, observations, events, vessels, *, version="1", authorize=False):
    """Apply an ordered append-only review log in memory. No accepted default.

    Each new version of the same link cites its current decision. Reparenting
    requires retiring the prior accepted link explicitly, then accepting another.
    """
    endpoints = {"observations": observations, "vessel_times": events, "vessels": vessels,
                 "encounters": {encounter(e): e for e in events}}
    seen, latest, accepted = set(), {}, {}
    for r in rows:
        rel, child, parent = r["relation"], r["child_id"], r["parent_id"]
        kind = (r["child_type"], r["parent_type"])
        require(ENDPOINTS.get(rel) == kind and child in endpoints[kind[0]]
                and parent in endpoints[kind[1]], "Invalid association endpoint")
        require(all(isinstance(r[k], str) and r[k].strip() for k in
                    ("reason", "method", "evidence_table", "evidence_key", "curation_version")),
                "Missing decision provenance")
        require(r["policy_version"] == POLICY_VERSION and
                (r["score"] is None or isfinite(r["score"])), "Invalid review policy or score")
        aid, did = r["association_id"], r["decision_id"]
        require(aid == vtor.uid("association", rel, child, parent) and did not in seen
                and did == vtor.uid("decision", {k: v for k, v in r.items() if k != "decision_id"}),
                "Duplicate or invalid decision identity")
        seen.add(did)
        if rel == "TARGET_EVENT":
            require(observations[child]["data_take_group_id"] == events[parent]["data_take_group_id"],
                    "Incompatible data-take")
        if rel == "EVENT_ENCOUNTER":
            require(parent == encounter(child), "Only singleton encounters supported")
        if r["curation_version"] != version:
            continue
        old = latest.get(aid)
        require(r["supersedes"] == (old["decision_id"] if old else None), "Stale supersession")
        status = r["status"]
        require(status in {"candidate", "accepted", "rejected", "superseded"}, "Unknown review status")
        require(status != "superseded" or old is not None, "Missing prior decision")
        if status != "candidate" or old:
            stamp = vtor.timestamp(r["decided_utc"])
            require(r["reviewer"] and r["reviewer"].strip() and stamp is not None, "Review provenance required")
            if old and old["decided_utc"]:
                require(stamp >= vtor.timestamp(old["decided_utc"]), "Backdated decision")
        slot = (rel, child)
        if old and old["status"] == "accepted":
            del accepted[slot]
        if status == "accepted":
            require(authorize, "Explicit authorization required")
            require(slot not in accepted, "Competing accepted parents")
            accepted[slot] = parent
        latest[aid] = r
    groups = defaultdict(list)
    for (rel, child), parent in accepted.items():
        if rel == "TARGET_EVENT":
            groups[parent].append(observations[child])
    for event, members in groups.items():
        check_event(members, events[event]["data_take_group_id"])
    return [r for r in latest.values() if r["status"] != "superseded"]


def validate_crosswalk(observations, events, vessels, rows):
    active = replay(rows, observations, events, vessels)
    groups = defaultdict(list)
    membership = defaultdict(list)
    for o in observations.values():
        groups[o["time_candidate_id"]].append(o)
        membership[o["vessel_candidate_id"]].append(o["observation_id"])
    require(set(groups) == set(events) and set(membership) == set(vessels), "Missing candidate members")
    for key, group in groups.items():
        check_event(group, events[key]["data_take_group_id"])
    for key, ids in membership.items():
        require(vessels[key]["membership_sha256"] == digest(sorted(ids)), "Stale vessel membership")
    require(len(active) == len(observations) + 2 * len(events)
            and all(r["status"] == "candidate" for r in active), "Unexpected membership change")
