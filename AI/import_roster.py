"""Extract a versioned roster snapshot from an exported Retro Bowl INI save."""
import argparse
import hashlib
import json
import math
import re
import struct
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROSTERS = BASE / "rosters"
PATTERN = re.compile(r'^\s*roster_(\d+)\s*=\s*"([0-9a-f]+)"\s*$', re.I)
ROLES = {1: "QB", 2: "RB", 3: "TE", 4: "WR", 5: "OL", 6: "DL", 7: "LB", 8: "DB", 9: "DB", 10: "K"}
OFFENSE = {1, 2, 3, 4, 5}


def parse_record(hex_value):
    data = bytes.fromhex(hex_value)
    pos = 0

    def take(size):
        nonlocal pos
        if size < 0 or pos + size > len(data):
            raise ValueError("truncated roster record")
        result = data[pos:pos + size]
        pos += size
        return result

    def integer():
        return struct.unpack("<i", take(4))[0]

    integer()  # GameMaker record header
    count = integer()
    if not 0 <= count <= 1000:
        raise ValueError("invalid field count")
    fields = {}
    for _ in range(count):
        if integer() != 1:
            raise ValueError("invalid field name type")
        key = take(integer()).decode("utf-8")
        kind = integer()
        if kind == 0:
            value = struct.unpack("<d", take(8))[0]
            if not math.isfinite(value):
                raise ValueError(f"invalid number in {key}")
        elif kind == 1:
            value = take(integer()).decode("utf-8")
        elif kind == 13:
            value = take(8).hex()
        else:
            raise ValueError(f"unsupported field type {kind} in {key}")
        fields[key] = value
    if pos != len(data):
        raise ValueError("unexpected trailing bytes")
    return fields


def import_save(save: Path):
    players = []
    roster_count = 0
    for line in save.read_text(encoding="utf-8-sig").splitlines():
        match = PATTERN.match(line)
        if not match:
            continue
        try:
            record = parse_record(match.group(2))
        except (ValueError, UnicodeError) as error:
            raise ValueError(f"Invalid roster_{match.group(1)}: {error}") from error
        roster_count += 1
        first = str(record.get("fname", "")).strip()
        last = str(record.get("lname", "")).strip()
        position = record.get("position")
        if position not in OFFENSE:
            continue
        players.append({
            "roster_id": int(match.group(1)), "first_name": first, "last_name": last,
            "display_name": f"{first[:1]}.{last}" if first and last else None,
            "position_code": position, "role": ROLES.get(position),
            "ratings": {key: record.get(key) for key in ("speed", "strength", "skill", "stamina")},
            "potential": {key: record.get("max_" + key) for key in ("speed", "strength", "skill", "stamina")},
        })
    if not roster_count:
        raise ValueError("No roster_N player records found in the save.")
    content = {"version": 2, "scope": "offense", "players": players}
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    snapshot = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    ROSTERS.mkdir(exist_ok=True)
    (ROSTERS / f"{snapshot}.json").write_text(json.dumps({"snapshot_id": snapshot, **content}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp = ROSTERS / "active.tmp"
    tmp.write_text(snapshot + "\n", encoding="utf-8")
    tmp.replace(ROSTERS / "active.txt")
    return snapshot, len(players)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path, help="Exported savedata.ini file")
    args = parser.parse_args()
    try:
        snapshot, count = import_save(args.save)
    except (ValueError, OSError, UnicodeError) as error:
        raise SystemExit(str(error)) from error
    print(f"Imported {count} players; active roster snapshot: {snapshot}")
    print(f"Snapshot: {ROSTERS / (snapshot + '.json')}")


if __name__ == "__main__":
    main()
