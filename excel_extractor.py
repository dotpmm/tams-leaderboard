import json

with open("grid.json", "r", encoding="utf-8") as f:
    data = json.load(f)

converted = [
    {
        "EventID": i,
        "Event": item.get("Event"),
        "Building": item.get("Building"),
        "Venue": item.get("Venue"),
    }
    for i, item in enumerate(data, start=1)
]

with open("grid_converted.json", "w", encoding="utf-8") as f:
    json.dump(converted, f, indent=2, ensure_ascii=False)