from bhume import load
from bhume.score import score_file

for village_name in ["malatavadi", "vadnerbhairav"]:
    print(f"\n=== {village_name} ===")
    village = load(f"data/{village_name}")
    sc = score_file(f"data/{village_name}/predictions.geojson", village)
    print(sc)
