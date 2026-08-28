import pandas as pd
import json

df = pd.read_excel(
    "active_registrations_2026-08-27.xlsx",
    sheet_name="Team Members"
)

df = df[["Event", "School", "Member Name"]]

data = df.to_dict(orient="records")

with open("finalreglist.json", "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)