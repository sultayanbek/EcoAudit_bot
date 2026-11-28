"""База знаний: материалы, пункты приёма и поиск ближайших пунктов."""
import csv
import json
import math
from pathlib import Path

DATA = Path(__file__).parent / "data"

# Справочник материалов: id -> {name, examples, recyclable, prepare}
with open(DATA / "materials.json", encoding="utf-8") as f:
    MATERIALS: dict = json.load(f)


def load_points() -> list[dict]:
    """Читает пункты приёма из data/points.csv."""
    points = []
    with open(DATA / "points.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            row["lat"] = float(row["lat"])
            row["lon"] = float(row["lon"])
            row["materials"] = {m.strip() for m in row["materials"].split(";") if m.strip()}
            points.append(row)
    return points


POINTS = load_points()


def distance_km(lat1, lon1, lat2, lon2) -> float:
    """Расстояние между двумя точками на Земле (формула гаверсинуса)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_points(lat: float, lon: float, material_ids: set[str], n: int = 3) -> list[dict]:
    """Ближайшие n пунктов, которые принимают хотя бы один из материалов.

    Пункты отсортированы по расстоянию: сначала самый близкий.
    """
    result = []
    for p in POINTS:
        accepts = p["materials"] & material_ids
        if not accepts:
            continue
        d = distance_km(lat, lon, p["lat"], p["lon"])
        result.append({**p, "distance": d, "accepts": accepts})
    result.sort(key=lambda p: p["distance"])
    return result[:n]
