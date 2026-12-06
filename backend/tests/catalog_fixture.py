import json
from pathlib import Path

PROFILE = json.loads(
    (
        Path(__file__).parents[1]
        / "migrations"
        / "profiles"
        / "0022_catalog_profiles.json"
    ).read_text()
)["milon"]

SEASONAL = PROFILE["behavior"]["seasonal"]
